from html import escape
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from string import Template
from urllib.parse import parse_qs, quote, urlsplit

from freshstock.domain import LOCATION_TYPES, WRITE_OFF_REASONS, expiry_status
from freshstock.selection import ProductSelectionService


def _e(value) -> str:
    return escape(str(value), quote=True)


def _quantity(value) -> str:
    return f"{value:g}"


def _batch_count_label(count):
    last_two = count % 100
    last = count % 10
    if 11 <= last_two <= 14:
        word = "партий"
    elif last == 1:
        word = "партия"
    elif 2 <= last <= 4:
        word = "партии"
    else:
        word = "партий"
    return f"{count} {word}"


def _page_heading(eyebrow, title, description, action=""):
    return (
        '<div class="page-heading"><div>'
        f'<p class="eyebrow">{_e(eyebrow)}</p><h1>{_e(title)}</h1>'
        f'<p class="heading-copy">{_e(description)}</p></div>{action}</div>'
    )


def _status(batch):
    status, _, label = expiry_status(batch["expires_at"])
    if status in ("today", "urgent"):
        label = f"{label} · {batch['expires_at'][-2:]}.{batch['expires_at'][5:7]}"
    return f'<span class="status-pill {status}">{_e(label)}</span>'


def _overview(snapshot):
    locations = snapshot["locations"]
    batches = snapshot["batches"]
    urgent_batches = [
        batch for batch in batches
        if expiry_status(batch["expires_at"])[0] in ("expired", "today", "urgent")
    ]
    distinct_products = len({batch["product_name"].casefold() for batch in batches})
    stats = [
        ("Активных партий", len(batches), "всего в запасах", "▤", "mint"),
        ("Мест хранения", len(locations), "организованных зон", "▦", "lavender"),
        ("Скоро истекает", len(urgent_batches), "требуют внимания", "◷", "peach"),
        ("Продуктов", distinct_products, "разных наименований", "↗", "blue"),
    ]
    stats_html = "".join(
        f'<article class="stat-card"><span class="stat-icon {tone}">{icon}</span>'
        f'<div class="stat-label">{_e(label)}</div><div class="stat-value">{value}</div>'
        f'<div class="stat-hint">{_e(hint)}</div></article>'
        for label, value, hint, icon, tone in stats
    )

    near_expiry = sorted(batches, key=lambda item: item["expires_at"])[:4]
    if near_expiry and not urgent_batches:
        near_expiry = [batch for batch in near_expiry if expiry_status(batch["expires_at"])[0] != "fresh"]
    if near_expiry:
        expiry_html = "".join(
            '<div class="expiry-row">'
            f'<span class="product-avatar {"avatar-red" if expiry_status(batch["expires_at"])[0] == "expired" else "avatar-yellow"}">'
            f'{_e(batch["product_name"][:1].upper())}</span>'
            f'<div class="expiry-product"><strong>{_e(batch["product_name"])}</strong>'
            f'<small>{_e(batch["location_name"])}</small></div>'
            f'<span class="expiry-amount">{_quantity(batch["quantity"])} {_e(batch["unit"])}</span>'
            f'{_status(batch)}</div>'
            for batch in near_expiry
        )
    else:
        expiry_html = (
            '<div class="empty-inline"><span class="success-dot">✓</span>'
            '<span><strong>Всё в порядке</strong><small>Нет партий с близким сроком годности.</small></span></div>'
        )

    type_icons = {"refrigerator": "▥", "freezer": "❄", "pantry": "▤", "other": "⌂"}
    location_html = "".join(
        '<div class="location-summary">'
        f'<span class="location-icon {_e(location["type"])}">{type_icons[location["type"]]}</span>'
        f'<span class="location-summary-name"><strong>{_e(location["name"])}</strong>'
        f'<small>{LOCATION_TYPES[location["type"]]}</small></span>'
        f'<span class="location-summary-count">{_batch_count_label(sum(1 for batch in batches if batch["location_id"] == location["id"]))}</span></div>'
        for location in locations[:4]
    ) or '<div class="empty-inline">Добавьте первое место хранения.</div>'

    activity_html = "".join(
        '<div class="activity-row"><span class="activity-icon">↘</span>'
        f'<div class="activity-copy"><strong>{_e(item["product_name"])}</strong>'
        f'<small>{WRITE_OFF_REASONS[item["reason"]]} · {_e(item["created_at"][:10])}</small></div>'
        f'<span class="activity-amount">−{_quantity(item["quantity"])} {_e(item["unit"])}</span></div>'
        for item in snapshot["activity"]
    ) or (
        '<div class="empty-inline"><span class="activity-icon">↘</span>'
        '<span><strong>Пока нет списаний</strong><small>Здесь появится история операций с остатками.</small></span></div>'
    )

    return (
        _page_heading(
            "ВАШИ ПРОДУКТЫ — ПОД КОНТРОЛЕМ",
            "Добро пожаловать 👋",
            "Вот что происходит с вашими запасами сегодня.",
            '<a class="button button-secondary" href="/inventory">Все запасы <span>→</span></a>',
        )
        + f'<div class="stats-grid">{stats_html}</div>'
        + '<div class="overview-grid">'
        + '<section class="panel expiry-panel"><div class="panel-heading"><div><h2>Скоро истекает срок</h2>'
        + '<p>Партии, которым нужно уделить внимание</p></div><a class="text-button" href="/inventory?expiry=urgent">Все партии →</a></div>'
        + expiry_html + '</section>'
        + '<section class="panel locations-panel"><div class="panel-heading"><div><h2>Места хранения</h2>'
        + '<p>Организуйте продукты по зонам</p></div><a class="icon-button" href="/locations/new" aria-label="Добавить место хранения">＋</a></div>'
        + location_html + '<a class="location-link" href="/locations">Управление хранением →</a></section></div>'
        + '<section class="panel activity-panel"><div class="panel-heading"><div><h2>Недавние списания</h2>'
        + '<p>История изменений остатков</p></div><a class="text-button" href="/history">Вся история →</a></div>'
        + activity_html + '</section>'
    )


def _inventory(snapshot, query=None, error=""):
    query = query or {}
    search = query.get("q", "")
    expiry_filter = query.get("expiry", "all")
    location_filter = query.get("location", "all")
    locations = snapshot["locations"]
    batches = snapshot["batches"]
    filtered = []
    for batch in batches:
        status = expiry_status(batch["expires_at"])[0]
        searchable = f'{batch["product_name"]} {batch["category"]} {batch["location_name"]}'.casefold()
        if search.casefold() not in searchable:
            continue
        if expiry_filter == "urgent" and status not in ("urgent", "today"):
            continue
        if expiry_filter == "expired" and status != "expired":
            continue
        if expiry_filter == "fresh" and status != "fresh":
            continue
        if location_filter != "all" and batch["location_id"] != location_filter:
            continue
        filtered.append(batch)

    location_options = "".join(
        f'<option value="{_e(location["id"])}" {"selected" if location["id"] == location_filter else ""}>'
        f'{_e(location["name"])}</option>'
        for location in locations
    )
    table_rows = "".join(
        '<tr>'
        f'<td><div class="table-product"><span class="product-avatar avatar-green">{_e(batch["product_name"][:1].upper())}</span>'
        f'<div><strong>{_e(batch["product_name"])}</strong><small>Поступило {_e(batch["received_at"])}</small></div></div></td>'
        f'<td><span class="category-label">{_e(batch["category"])}</span></td>'
        f'<td><strong class="quantity-value">{_quantity(batch["quantity"])} <span>{_e(batch["unit"])}</span></strong></td>'
        f'<td><span class="table-location">{_e(batch["location_name"])}</span></td>'
        f'<td>{_status(batch)}</td>'
        f'<td><div class="batch-actions"><a class="row-action" href="/batches/edit?id={quote(batch["id"])}">Изменить</a>'
        f'<details class="writeoff-details"><summary>Списать</summary>'
        f'<form method="post" action="/write-off" class="writeoff-form">'
        f'<input type="hidden" name="batch_id" value="{_e(batch["id"])}">'
        f'<label>Количество<input type="number" name="quantity" min="0.01" max="{_quantity(batch["quantity"])}" step="0.01" value="{_quantity(batch["quantity"])}" required></label>'
        '<label>Причина<select name="reason">'
        + "".join(f'<option value="{key}">{label}</option>' for key, label in WRITE_OFF_REASONS.items())
        + '</select></label><button class="button button-danger button-small" type="submit">Подтвердить</button></form></details></div></td></tr>'
        for batch in filtered
    )
    if error:
        error_html = f'<p class="form-error page-error" role="alert">{_e(error)}</p>'
    else:
        error_html = ""
    empty_html = (
        '<div class="empty-state"><span class="empty-icon">◌</span><strong>Партии не найдены</strong>'
        '<p>Попробуйте изменить фильтры или добавьте новую партию.</p>'
        '<a class="button button-primary button-small" href="/batches/new">＋ Добавить партию</a></div>'
    )
    table_html = (
        '<div class="table-wrap"><table><thead><tr><th>ПРОДУКТ</th><th>КАТЕГОРИЯ</th><th>ОСТАТОК</th>'
        '<th>МЕСТО</th><th>СРОК ГОДНОСТИ</th><th></th></tr></thead><tbody>'
        + table_rows + '</tbody></table></div>'
    ) if filtered else empty_html
    action = '<a class="button button-primary" href="/batches/new">＋ Добавить партию</a>'
    return (
        _page_heading("УЧЁТ ПАРТИЙ", "Запасы", "Все продукты и партии в ваших местах хранения.", action)
        + error_html
        + '<form class="inventory-toolbar" method="get" action="/inventory">'
        + f'<label class="search-box"><span aria-hidden="true">⌕</span><input name="q" type="search" value="{_e(search)}" placeholder="Найти продукт..."></label>'
        + '<label class="select-wrap"><span class="visually-hidden">Фильтр по сроку годности</span><select name="expiry">'
        + "".join(
            f'<option value="{value}" {"selected" if expiry_filter == value else ""}>{label}</option>'
            for value, label in (("all", "Все сроки"), ("urgent", "Скоро истекает"), ("expired", "Просрочено"), ("fresh", "В порядке"))
        )
        + '</select></label>'
        + f'<label class="select-wrap"><span class="visually-hidden">Место хранения</span><select name="location"><option value="all">Все места</option>{location_options}</select></label>'
        + '<button class="button button-secondary button-small" type="submit">Фильтровать</button></form>'
        + f'<div class="panel inventory-panel">{table_html}</div>'
        + f'<p class="table-footnote">Показано {len(filtered)} из {len(batches)} активных партий</p>'
    )


def _history(activities, page, page_count, total):
    rows = "".join(
        '<div class="history-row"><span class="activity-icon">↘</span>'
        f'<div class="activity-copy"><strong>{_e(item["product_name"])}</strong>'
        f'<small>{WRITE_OFF_REASONS[item["reason"]]} · {_e(item["created_at"])}</small></div>'
        f'<span class="activity-amount">−{_quantity(item["quantity"])} {_e(item["unit"])}</span></div>'
        for item in activities
    )
    if not rows:
        rows = (
            '<div class="empty-state"><span class="empty-icon">↘</span>'
            '<strong>История пока пуста</strong>'
            '<p>Здесь появятся записи, когда вы спишете продукт.</p>'
            '<a class="button button-primary button-small" href="/inventory">Перейти к запасам</a></div>'
        )
    pagination = ""
    if page_count > 1:
        previous_link = (
            f'<a class="button button-secondary button-small" href="/history?page={page - 1}">← Назад</a>'
            if page > 1 else '<span class="button button-secondary button-small disabled-control">← Назад</span>'
        )
        next_link = (
            f'<a class="button button-secondary button-small" href="/history?page={page + 1}">Дальше →</a>'
            if page < page_count else '<span class="button button-secondary button-small disabled-control">Дальше →</span>'
        )
        pagination = (
            f'<div class="pagination">{previous_link}<span>Страница {page} из {page_count}</span>{next_link}</div>'
        )
    return (
        _page_heading("ЖУРНАЛ ОПЕРАЦИЙ", "История списаний", "Записи о продуктах, которые были использованы или списаны.")
        + f'<section class="panel history-panel">{rows}</section>{pagination}'
        + f'<p class="table-footnote">Всего записей: {total}</p>'
    )


def _selection(snapshot, selection_service, selected_item="", quantity="1", plan=None, error=""):
    options = selection_service.options()
    option_ids = {option["id"] for option in options}
    if selected_item not in option_ids:
        selected_item = options[0]["id"] if options else ""
    option_html = "".join(
        f'<option value="{_e(option["id"])}" {"selected" if option["id"] == selected_item else ""}>'
        f'{_e(option["product_name"])} · {_e(option["unit"])} · доступно {_quantity(option["available_quantity"])}'
        f'</option>'
        for option in options
    )
    if options:
        product_field = (
            '<label class="field-label">Продукт и единица измерения'
            f'<select name="batch_id" required>{option_html}</select></label>'
            '<label class="field-label">Сколько нужно<input type="number" name="quantity" min="0.01" '
            f'step="0.01" value="{_e(quantity)}" required></label>'
            '<button class="button button-primary" type="submit">Подобрать партии <span>→</span></button>'
        )
    else:
        product_field = (
            '<p class="selection-no-products">Нет доступных партий с неистёкшим сроком годности. '
            'Добавьте подходящую партию в разделе «Запасы».</p>'
        )

    error_html = f'<p class="form-error page-error" role="alert">{_e(error)}</p>' if error else ""
    plan_html = ""
    if plan:
        allocation_rows = "".join(
            '<div class="allocation-row">'
            f'<span class="allocation-index">{index}</span>'
            f'<div class="allocation-copy"><strong>{_e(allocation.batch["location_name"])}</strong>'
            f'<small>Годен до {_e(allocation.batch["expires_at"])}</small></div>'
            f'<span class="allocation-quantity">{_quantity(allocation.quantity)} {_e(plan.unit)}</span>'
            f'{_status(allocation.batch)}</div>'
            for index, allocation in enumerate(plan.allocations, start=1)
        )
        if plan.shortage:
            outcome = (
                f'<p class="selection-warning">Не хватает {_quantity(plan.shortage)} {_e(plan.unit)}. '
                f'В доступных партиях есть {_quantity(plan.available_quantity)} {_e(plan.unit)}.</p>'
            )
        else:
            outcome = (
                f'<p class="selection-success">Достаточно продукта: подобрано '
                f'{_quantity(plan.requested_quantity)} {_e(plan.unit)}.</p>'
            )
        plan_html = (
            '<section class="panel selection-plan"><div class="panel-heading"><div>'
            f'<p class="eyebrow">ПЛАН ПОДБОРА</p><h2>{_e(plan.product_name)}</h2>'
            f'<p>Нужно {_quantity(plan.requested_quantity)} {_e(plan.unit)} · доступно '
            f'{_quantity(plan.available_quantity)} {_e(plan.unit)}</p></div></div>'
            f'{outcome}<div class="allocation-list">{allocation_rows}</div>'
            '<p class="selection-disclaimer">Это рекомендация: остатки не изменены. '
            'После фактического использования спишите количество в разделе «Запасы».</p></section>'
        )

    soon = sorted(
        (
            option for option in options
            if expiry_status(option["expires_at"])[1] <= 7
        ),
        key=lambda option: option["expires_at"],
    )[:5]
    soon_html = "".join(
        '<div class="expiry-row">'
        f'<span class="product-avatar avatar-yellow">{_e(option["product_name"][:1].upper())}</span>'
        f'<div class="expiry-product"><strong>{_e(option["product_name"])}</strong>'
        f'<small>{_e(option["location_name"])} · {expiry_status(option["expires_at"])[2]}</small></div>'
        f'<span class="expiry-amount">{_quantity(option["available_quantity"])} {_e(option["unit"])}</span>'
        f'<a class="text-button" href="/selection?item={quote(option["id"])}">Подобрать</a></div>'
        for option in soon
    ) or '<div class="empty-inline"><span class="success-dot">✓</span><span><strong>Срочных партий нет</strong><small>Пока все пригодные продукты хранятся с запасом по сроку.</small></span></div>'

    return (
        _page_heading(
            "ПЛАНИРОВАНИЕ ИСПОЛЬЗОВАНИЯ",
            "Подбор продуктов",
            "Выберите продукт — система распределит нужное количество по партиям с ближайшим сроком.",
        )
        + error_html
        + '<div class="selection-layout"><section class="panel selection-form-panel">'
        + '<div class="panel-heading"><div><h2>Что нужно для блюда?</h2>'
        + '<p>Сначала предложим партию, которая испортится раньше.</p></div><span class="selection-spark">✳</span></div>'
        + f'<form method="post" action="/selection">{product_field}</form>'
        + '<p class="selection-note">Просроченные партии автоматически исключаются из подбора. '
        + 'Партии с сегодняшним сроком годности ещё доступны для использования.</p></section>'
        + '<aside class="panel selection-info"><span class="info-icon">↗</span><h2>Правило FEFO</h2>'
        + '<p><strong>First Expired, First Out</strong> — в первую очередь используем продукты, '
        + 'у которых раньше истекает срок годности.</p><div class="selection-info-line">'
        + '<span>1</span><span>Берём партию с ближайшим сроком</span></div><div class="selection-info-line">'
        + '<span>2</span><span>При необходимости добавляем следующую</span></div></aside></div>'
        + plan_html
        + '<section class="panel selection-soon"><div class="panel-heading"><div><h2>Лучше использовать скоро</h2>'
        + '<p>Подходящие продукты со сроком годности в ближайшие 7 дней</p></div></div>'
        + soon_html + '</section>'
    )


def _locations(snapshot, error=""):
    type_icons = {"refrigerator": "▥", "freezer": "❄", "pantry": "▤", "other": "⌂"}
    cards = []
    for location in snapshot["locations"]:
        batches = [batch for batch in snapshot["batches"] if batch["location_id"] == location["id"]]
        products = len({batch["product_name"].casefold() for batch in batches})
        urgent = sum(expiry_status(batch["expires_at"])[0] in ("expired", "today", "urgent") for batch in batches)
        card_action = (
            f'<form method="post" action="/locations/delete" class="delete-location-form">'
            f'<input type="hidden" name="location_id" value="{_e(location["id"])}">'
            '<button class="more-button" type="submit" title="Удалить место">Удалить</button></form>'
        ) if not any(item["location_id"] == location["id"] for item in snapshot["all_batches"]) else (
            '<span class="location-in-use" title="Нельзя удалить: в этом месте сохранены партии">Есть партии</span>'
        )
        cards.append(
            f'<article class="location-card"><div class="location-card-top">'
            f'<span class="location-icon large {_e(location["type"])}">{type_icons[location["type"]]}</span>{card_action}</div>'
            f'<p class="location-type">{LOCATION_TYPES[location["type"]]}</p><h2>{_e(location["name"])}</h2>'
            f'<div class="location-card-stats"><span><strong>{len(batches)}</strong><small>активных партий</small></span>'
            f'<span><strong>{products}</strong><small>разных продуктов</small></span></div>'
            f'<div class="location-card-footer">{"<span class=warning-note>◷ " + str(urgent) + " требуют внимания</span>" if urgent else "<span class=ok-note>✓ Сроки в порядке</span>"}'
            f'<a class="text-button" href="/inventory?location={quote(location["id"])}">Открыть →</a></div></article>'
        )
    if not cards:
        cards.append(
            '<div class="empty-state"><span class="empty-icon">▦</span><strong>Пока нет мест хранения</strong>'
            '<p>Добавьте холодильник, кладовую или другую зону.</p>'
            '<a class="button button-primary" href="/locations/new">＋ Добавить место</a></div>'
        )
    return (
        _page_heading(
            "ОРГАНИЗАЦИЯ ПРОСТРАНСТВА",
            "Места хранения",
            "Холодильник, морозилка, кладовая — всё на своих местах.",
            '<a class="button button-primary" href="/locations/new">＋ Добавить место</a>',
        )
        + (f'<p class="form-error page-error" role="alert">{_e(error)}</p>' if error else "")
        + f'<div class="location-grid">{"".join(cards)}</div>'
    )


def _location_form(error="", values=None):
    values = values or {}
    options = "".join(
        f'<option value="{key}" {"selected" if values.get("type") == key else ""}>{label}</option>'
        for key, label in LOCATION_TYPES.items()
    )
    return (
        _page_heading("ОРГАНИЗАЦИЯ", "Новое место хранения", "Добавьте зону для размещения партий.")
        + f'<section class="panel form-panel"><form method="post" action="/locations/create">'
        + '<label class="field-label">Название<input name="name" required maxlength="50" '
        + f'value="{_e(values.get("name", ""))}" placeholder="Например, Верхняя полка"></label>'
        + f'<label class="field-label">Тип хранения<select name="type">{options}</select></label>'
        + (f'<p class="form-error" role="alert">{_e(error)}</p>' if error else "")
        + '<div class="form-actions"><a class="button button-secondary" href="/locations">Отмена</a>'
        + '<button class="button button-primary" type="submit">Добавить место</button></div></form></section>'
    )


def _batch_form(snapshot, error="", values=None, batch_id=""):
    values = values or {}
    if not snapshot["locations"]:
        return (
            _page_heading("НОВАЯ ПОСТАВКА", "Добавить партию", "Для начала создайте место хранения.")
            + '<section class="panel form-panel"><p>У вас пока нет мест хранения.</p>'
            + '<a class="button button-primary" href="/locations/new">＋ Добавить место</a></section>'
        )
    categories = ("Молочные продукты", "Овощи и фрукты", "Мясо и рыба", "Бакалея", "Напитки", "Другое")
    units = ("шт.", "кг", "г", "л", "мл", "уп.")
    locations = "".join(
        f'<option value="{_e(location["id"])}" {"selected" if values.get("location_id") == location["id"] else ""}>'
        f'{_e(location["name"])}</option>'
        for location in snapshot["locations"]
    )
    category_options = "".join(
        f'<option {"selected" if values.get("category") == category else ""}>{category}</option>'
        for category in categories
    )
    unit_options = "".join(
        f'<option {"selected" if values.get("unit") == unit else ""}>{unit}</option>'
        for unit in units
    )
    if values.get("category") and values["category"] not in categories:
        category_options = f'<option selected>{_e(values["category"])}</option>' + category_options
    if values.get("unit") and values["unit"] not in units:
        unit_options = f'<option selected>{_e(values["unit"])}</option>' + unit_options
    today = date.today().isoformat()
    is_edit = bool(batch_id)
    form_action = "/batches/update" if is_edit else "/batches/create"
    heading = "Редактировать партию" if is_edit else "Добавить партию"
    description = "Обновите данные партии или переместите её в другое место хранения." if is_edit else "Запишите продукт, остаток и срок годности."
    submit_label = "Сохранить изменения" if is_edit else "Сохранить партию"
    hidden_id = f'<input type="hidden" name="batch_id" value="{_e(batch_id)}">' if is_edit else ""
    return (
        _page_heading("УЧЁТ ПАРТИИ", heading, description)
        + f'<section class="panel form-panel"><form method="post" action="{form_action}">{hidden_id}'
        + f'<label class="field-label">Название продукта<input name="product_name" required maxlength="80" value="{_e(values.get("product_name", ""))}" placeholder="Например, Молоко"></label>'
        + '<div class="form-row"><label class="field-label">Категория<select name="category">'
        + category_options + '</select></label><label class="field-label">Место хранения<select name="location_id" required>'
        + locations + '</select></label></div>'
        + '<div class="form-row quantity-row"><label class="field-label">Количество<input name="quantity" type="number" min="0.01" step="0.01" required '
        + f'value="{_e(values.get("quantity", ""))}" placeholder="0"></label><label class="field-label">Единица<select name="unit">{unit_options}</select></label></div>'
        + '<div class="form-row"><label class="field-label">Дата поступления<input name="received_at" type="date" required '
        + f'value="{_e(values.get("received_at", today))}"></label><label class="field-label">Годен до<input name="expires_at" type="date" required '
        + f'value="{_e(values.get("expires_at", today))}"></label></div>'
        + (f'<p class="form-error" role="alert">{_e(error)}</p>' if error else "")
        + '<div class="form-actions"><a class="button button-secondary" href="/inventory">Отмена</a>'
        + f'<button class="button button-primary" type="submit">{submit_label}</button></div></form></section>'
    )


BASE_TEMPLATE = Template("""<!doctype html>
<html lang="ru"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="theme-color" content="#f5f7f3"><meta name="description" content="Учёт продуктов, партий и сроков годности.">
<title>$title — Fresh Stock</title><link rel="stylesheet" href="/styles.css">
</head><body><div class="app-shell">
<aside class="sidebar"><a class="brand" href="/" aria-label="Fresh Stock — главная"><span class="brand-mark">f</span><span>fresh<span class="brand-light">stock</span></span></a>
<div class="workspace-label">УПРАВЛЕНИЕ</div><nav class="main-nav" aria-label="Основная навигация">
<a class="nav-link $overview_active" href="/"><span class="nav-icon">⌂</span>Обзор</a>
<a class="nav-link $inventory_active" href="/inventory"><span class="nav-icon">▤</span>Запасы<span class="nav-count">$batch_count</span></a>
<a class="nav-link $selection_active" href="/selection"><span class="nav-icon">✳</span>Подбор</a>
<a class="nav-link $history_active" href="/history"><span class="nav-icon">◷</span>История</a>
<a class="nav-link $locations_active" href="/locations"><span class="nav-icon">▦</span>Хранение</a></nav>
<div class="sidebar-bottom"><div class="sidebar-tip"><span class="tip-icon">✳</span><strong>Меньше потерь</strong><p>Следите за сроками, чтобы продукты использовались вовремя.</p></div>
<div class="profile"><div class="avatar">Д</div><div><strong>Домашняя кухня</strong><small>Личный склад</small></div><span class="profile-dots">···</span></div></div></aside>
<main class="main-content"><header class="topbar"><div class="breadcrumb"><span>Рабочее пространство</span><span class="crumb-separator">/</span><strong>$title</strong></div>
<div class="topbar-right"><span class="today-label">$today</span><a class="button button-primary button-small" href="/batches/new">＋ <span>Добавить партию</span></a></div></header>
<div class="notice-wrap">$notice</div><section class="page-view active">$content</section></main></div></body></html>""")


class FreshStockHandler(BaseHTTPRequestHandler):
    server_version = "FreshStock/1.0"

    @property
    def service(self):
        return self.server.service

    def log_message(self, format_string, *args):
        print(f"{self.address_string()} - {format_string % args}")

    def _render(self, content, title, status=200, notice=""):
        snapshot = self.service.snapshot()
        notice_html = f'<p class="notice" role="status">{_e(notice)}</p>' if notice else ""
        html = BASE_TEMPLATE.substitute(
            title=_e(title),
            overview_active="active" if title == "Обзор" else "",
            inventory_active="active" if title == "Запасы" else "",
            selection_active="active" if title == "Подбор" else "",
            history_active="active" if title == "История списаний" else "",
            locations_active="active" if title in ("Хранение", "Места хранения") else "",
            batch_count=len(snapshot["batches"]),
            today=_e(date.today().strftime("%d.%m.%Y")),
            notice=notice_html,
            content=content,
        )
        self._send(html, status)

    def _send(self, body, status=200, content_type="text/html; charset=utf-8"):
        encoded = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(encoded)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; form-action 'self'; base-uri 'self'")
        self.end_headers()
        self.wfile.write(encoded)

    def _redirect(self, path, notice):
        self.send_response(303)
        self.send_header("Location", f"{path}?notice={quote(notice)}")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _fields(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length < 0 or length > 16_384:
            raise ValueError("Размер формы превышает допустимый.")
        raw = self.rfile.read(length).decode("utf-8")
        return {key: values[0] for key, values in parse_qs(raw, keep_blank_values=True).items()}

    def do_GET(self):
        parts = urlsplit(self.path)
        if parts.path == "/styles.css":
            css_path = self.server.project_root / "styles.css"
            self._send(css_path.read_bytes(), content_type="text/css; charset=utf-8")
            return
        query = {key: values[0] for key, values in parse_qs(parts.query).items()}
        notice = query.get("notice", "")
        if parts.path == "/":
            snapshot = self.service.snapshot()
            self._render(_overview(snapshot), "Обзор", notice=notice)
        elif parts.path == "/inventory":
            self._render(_inventory(self.service.snapshot(), query), "Запасы", notice=notice)
        elif parts.path == "/selection":
            self._render(
                _selection(
                    self.service.snapshot(),
                    self.server.selection_service,
                    selected_item=query.get("item", ""),
                ),
                "Подбор",
                notice=notice,
            )
        elif parts.path == "/history":
            page_size = 30
            total = self.service.repository.count_activity()
            page_count = max(1, (total + page_size - 1) // page_size)
            try:
                page = int(query.get("page", "1"))
            except ValueError:
                page = 1
            page = min(max(page, 1), page_count)
            activities = self.service.repository.list_activity(
                limit=page_size,
                offset=(page - 1) * page_size,
            )
            self._render(_history(activities, page, page_count, total), "История списаний", notice=notice)
        elif parts.path == "/locations":
            snapshot = self.service.snapshot()
            snapshot["all_batches"] = self.service.repository.list_batches(include_depleted=True)
            self._render(_locations(snapshot), "Места хранения", notice=notice)
        elif parts.path == "/batches/new":
            self._render(_batch_form(self.service.snapshot()), "Новая партия")
        elif parts.path == "/batches/edit":
            batch = self.service.repository.get_batch(query.get("id", ""))
            if batch is None:
                self._render(
                    '<section class="panel empty-state"><strong>Активная партия не найдена</strong>'
                    '<p>Возможно, она уже списана или удалена.</p>'
                    '<a class="button button-primary" href="/inventory">Вернуться к запасам</a></section>',
                    "Партия не найдена",
                    status=404,
                )
                return
            self._render(_batch_form(self.service.snapshot(), values=batch, batch_id=batch["id"]), "Редактирование партии")
        elif parts.path == "/locations/new":
            self._render(_location_form(), "Новое место")
        else:
            self._render(
                '<section class="panel empty-state"><strong>Страница не найдена</strong><p>Проверьте адрес и попробуйте ещё раз.</p><a class="button button-primary" href="/">На главную</a></section>',
                "Не найдено",
                status=404,
            )

    def do_POST(self):
        path = urlsplit(self.path).path
        try:
            values = self._fields()
            if path == "/locations/create":
                try:
                    self.service.add_location(values.get("name", ""), values.get("type", ""))
                except ValueError as error:
                    self._render(_location_form(str(error), values), "Новое место", status=400)
                    return
                self._redirect("/locations", "Место хранения добавлено.")
            elif path == "/locations/delete":
                try:
                    self.service.remove_location(values.get("location_id", ""))
                except ValueError as error:
                    snapshot = self.service.snapshot()
                    snapshot["all_batches"] = self.service.repository.list_batches(include_depleted=True)
                    self._render(_locations(snapshot, str(error)), "Места хранения", status=400)
                    return
                self._redirect("/locations", "Место хранения удалено.")
            elif path == "/batches/create":
                try:
                    self.service.add_batch(values)
                except ValueError as error:
                    self._render(_batch_form(self.service.snapshot(), str(error), values), "Новая партия", status=400)
                    return
                self._redirect("/inventory", "Партия добавлена в запасы.")
            elif path == "/batches/update":
                batch_id = values.get("batch_id", "")
                try:
                    self.service.update_batch(batch_id, values)
                except ValueError as error:
                    batch = self.service.repository.get_batch(batch_id)
                    if batch is None:
                        self._render(
                            '<section class="panel empty-state"><strong>Активная партия не найдена</strong>'
                            '<p>Возможно, она уже списана. Обновите список запасов.</p>'
                            '<a class="button button-primary" href="/inventory">К запасам</a></section>',
                            "Партия не найдена",
                            status=404,
                        )
                        return
                    self._render(
                        _batch_form(self.service.snapshot(), str(error), values, batch_id),
                        "Редактирование партии",
                        status=400,
                    )
                    return
                self._redirect("/inventory", "Изменения партии сохранены.")
            elif path == "/selection":
                try:
                    plan = self.server.selection_service.recommend(
                        values.get("batch_id", ""),
                        values.get("quantity", ""),
                    )
                except ValueError as error:
                    self._render(
                        _selection(
                            self.service.snapshot(),
                            self.server.selection_service,
                            selected_item=values.get("batch_id", ""),
                            quantity=values.get("quantity", ""),
                            error=str(error),
                        ),
                        "Подбор",
                        status=400,
                    )
                    return
                self._render(
                    _selection(
                        self.service.snapshot(),
                        self.server.selection_service,
                        selected_item=values.get("batch_id", ""),
                        quantity=values.get("quantity", ""),
                        plan=plan,
                    ),
                    "Подбор",
                )
            elif path == "/write-off":
                try:
                    self.service.write_off(
                        values.get("batch_id", ""),
                        values.get("quantity", ""),
                        values.get("reason", ""),
                    )
                except ValueError as error:
                    self._render(_inventory(self.service.snapshot(), error=str(error)), "Запасы", status=400)
                    return
                self._redirect("/inventory", "Списание сохранено.")
            else:
                self._render(
                    '<section class="panel empty-state"><strong>Действие не найдено</strong><p>Вернитесь к списку и повторите операцию.</p></section>',
                    "Не найдено",
                    status=404,
                )
        except (UnicodeDecodeError, ValueError) as error:
            self._render(
                f'<section class="panel empty-state"><strong>Не удалось обработать форму</strong><p>{_e(error)}</p></section>',
                "Ошибка",
                status=400,
            )


def create_server(address, service, project_root):
    server = ThreadingHTTPServer(address, FreshStockHandler)
    server.service = service
    server.selection_service = ProductSelectionService(service.repository)
    server.project_root = Path(project_root)
    return server
