"""将查询结果绘制为可独立分享的 SVG 图表。"""
from __future__ import annotations

import html
import math
import re
from numbers import Real
from typing import Any, Sequence


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, Real):
        return None
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def render_query_chart_svg(
    columns: Sequence[str],
    rows: Sequence[Sequence[Any]],
    category: str,
    value: str | None,
    chart_type: str = "bar",
    title: str | None = None,
    aggregation: str = "sum",
) -> str:
    """按查询结果生成柱状图、折线图或散点图 SVG。"""
    if chart_type not in {"bar", "line", "scatter"}:
        raise ValueError("图表类型必须是 bar、line 或 scatter。")
    if aggregation not in {"count", "sum", "average"}:
        raise ValueError("聚合方式必须是 count、sum 或 average。")
    try:
        category_index = columns.index(category)
    except ValueError as exc:
        raise ValueError(f"查询结果中没有横轴字段：{category}") from exc
    value_index = None
    if value is not None:
        try:
            value_index = columns.index(value)
        except ValueError as exc:
            raise ValueError(f"查询结果中没有数值字段：{value}") from exc
    if chart_type != "scatter" and aggregation != "count" and value_index is None:
        raise ValueError("求和或平均值聚合需要选择数值字段。")

    if chart_type == "scatter":
        if value_index is None:
            raise ValueError("散点图需要选择数值字段作为纵轴。")
        data_points = []
        for row in rows:
            if len(row) <= max(category_index, value_index):
                continue
            x_value = _number(row[category_index])
            y_value = _number(row[value_index])
            if x_value is not None and y_value is not None:
                data_points.append((x_value, y_value))
        if not data_points:
            raise ValueError("查询结果中没有可绘制的散点，请选择包含数字的横轴和纵轴。")
        labels = [f"{x_value:.6g}" for x_value, _y_value in data_points]
        values = [y_value for _x_value, y_value in data_points]
        chart_title = title or f"{value}与{category}散点图"
        x_values = [x_value for x_value, _y_value in data_points]
    else:
        groups: dict[Any, list[float | int]] = {}
        for row in rows:
            if len(row) <= category_index or (
                aggregation != "count" and value_index is not None and len(row) <= value_index
            ):
                continue
            label = row[category_index]
            if label is None:
                continue
            if aggregation == "count":
                number = 1
            else:
                raw_value = row[value_index]
                numeric_value = _number(raw_value)
                if numeric_value is None:
                    continue
                number = numeric_value
            try:
                group = groups.setdefault(label, [0.0, 0])
            except TypeError:
                continue
            new_count = int(group[1]) + 1
            if aggregation == "average":
                previous_average = float(group[0])
                total = number if new_count == 1 else previous_average + (
                    number / new_count - previous_average / new_count
                )
                if not math.isfinite(total):
                    raise ValueError(f"分类 {label} 的平均值超出可绘制范围。")
            else:
                total = float(group[0]) + number
                if not math.isfinite(total):
                    raise ValueError(f"分类 {label} 的数值合计超出可绘制范围。")
            group[0] = total
            group[1] = new_count

        if not groups:
            raise ValueError("查询结果中没有可绘制的数据，请检查分类字段和数值字段。")

        labels = list(groups)
        values = [
            float(groups[label][0])
            for label in labels
        ]
        measure = "行数" if aggregation == "count" else (value or "数值")
        chart_title = title or f"{measure}按{category}{'平均值' if aggregation == 'average' else '汇总'}"
        x_values = []

    aggregation_label = {"count": "计数", "sum": "求和", "average": "平均值"}[aggregation]
    width, height = 960, 560
    left, right, top, bottom = 82, 34, 84, 128
    plot_width, plot_height = width - left - right, height - top - bottom
    value_scale = max(1.0, *(abs(number) for number in values))
    scaled_values = [number / value_scale for number in values]
    minimum = min(0.0, *scaled_values)
    maximum = max(0.0, *scaled_values)
    if minimum == maximum:
        maximum = 1.0

    def y_position(scaled_number: float) -> float:
        return top + (maximum - scaled_number) / (maximum - minimum) * plot_height

    def text(x: float, y: float, content: str, **attributes: str) -> str:
        attrs = " ".join(
            f'{name.replace("_", "-")}="{html.escape(attribute, quote=True)}"'
            for name, attribute in attributes.items()
        )
        extra = f" {attrs}" if attrs else ""
        return f'<text x="{x:.2f}" y="{y:.2f}"{extra}>{html.escape(content)}</text>'

    elements = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" '
        'aria-labelledby="chart-title chart-description">',
        '<title id="chart-title">' + html.escape(chart_title) + '</title>',
        '<desc id="chart-description">'
        + html.escape(
            f"{category}为横轴，{(value or '行数')}为纵轴的散点图"
            if chart_type == "scatter"
            else f"{category}分类，{(value or '行数')}{aggregation_label}的"
            f"{'柱状图' if chart_type == 'bar' else '折线图'}"
        )
        + '</desc>',
        f'<rect width="{width}" height="{height}" fill="#ffffff"/>',
        text(
            width / 2, 38, chart_title, text_anchor="middle", font_family="sans-serif",
            font_size="22", font_weight="600", fill="#172033",
        ),
    ]

    # Y 轴网格、刻度与轴线。
    tick_count = 5
    for tick in range(tick_count + 1):
        scaled_tick = minimum + (maximum - minimum) * tick / tick_count
        y = y_position(scaled_tick)
        elements.append(
            f'<line x1="{left}" y1="{y:.2f}" x2="{width - right}" y2="{y:.2f}" '
            'stroke="#e6eaf0" stroke-width="1"/>'
        )
        elements.append(text(
            left - 12, y + 4, f"{scaled_tick * value_scale:.4g}", text_anchor="end",
            font_family="sans-serif", font_size="12", fill="#586579",
        ))

    baseline = y_position(0.0)
    elements.append(
        f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + plot_height}" '
        'stroke="#8793a5" stroke-width="1.2"/>'
    )
    elements.append(
        f'<line x1="{left}" y1="{baseline:.2f}" x2="{width - right}" y2="{baseline:.2f}" '
        'stroke="#8793a5" stroke-width="1.2"/>'
    )
    elements.append(text(
        24, top + plot_height / 2, value or "行数", text_anchor="middle", font_family="sans-serif",
        font_size="13", fill="#344054", transform=f"rotate(-90 24 {top + plot_height / 2:.2f})",
    ))
    elements.append(text(
        left + plot_width / 2, height - 18, category, text_anchor="middle",
        font_family="sans-serif", font_size="13", fill="#344054",
    ))

    count = len(labels)
    slot_width = plot_width / count
    if chart_type == "scatter":
        x_scale = max(1.0, *(abs(number) for number in x_values))
        scaled_x_values = [number / x_scale for number in x_values]
        x_minimum, x_maximum = min(scaled_x_values), max(scaled_x_values)
        x_span = x_maximum - x_minimum
        centers = [
            left + plot_width / 2 if x_span == 0 else left + (x - x_minimum) / x_span * plot_width
            for x in scaled_x_values
        ]
    else:
        centers = [left + (index + 0.5) * slot_width for index in range(count)]
    if chart_type == "bar":
        bar_width = min(54.0, slot_width * 0.66)
        for center, label, number, scaled_number in zip(centers, labels, values, scaled_values):
            y = y_position(scaled_number)
            rect_y = min(y, baseline)
            rect_height = max(1.0, abs(baseline - y))
            elements.append(
                f'<rect x="{center - bar_width / 2:.2f}" y="{rect_y:.2f}" '
                f'width="{bar_width:.2f}" height="{rect_height:.2f}" rx="3" fill="#4778d0">'
                f'<title>{html.escape(str(label))}：{number:.6g}</title></rect>'
            )
    elif chart_type == "line":
        points = " ".join(
            f"{center:.2f},{y_position(number):.2f}"
            for center, number in zip(centers, scaled_values)
        )
        elements.append(
            f'<polyline points="{points}" fill="none" stroke="#4778d0" '
            'stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>'
        )
        for center, label, number, scaled_number in zip(centers, labels, values, scaled_values):
            y = y_position(scaled_number)
            elements.append(
                f'<circle cx="{center:.2f}" cy="{y:.2f}" r="4.5" fill="#4778d0">'
                f'<title>{html.escape(str(label))}：{number:.6g}</title></circle>'
            )
    else:
        for center, (x_value, y_value), scaled_number in zip(centers, data_points, scaled_values):
            y = y_position(scaled_number)
            elements.append(
                f'<circle cx="{center:.2f}" cy="{y:.2f}" r="4.5" fill="#4778d0">'
                f'<title>{x_value:.6g}，{y_value:.6g}</title></circle>'
            )

    # 分类较多时稀疏显示刻度，避免文字互相覆盖，图形仍保留全部数据点。
    if chart_type == "scatter":
        for tick in range(5):
            scaled_x_value = x_minimum + (x_maximum - x_minimum) * tick / 4
            x_value = scaled_x_value * x_scale
            x = left + plot_width * tick / 4
            elements.append(text(
                x, top + plot_height + 22, f"{x_value:.4g}", text_anchor="middle",
                font_family="sans-serif", font_size="11", fill="#586579",
            ))
    else:
        label_step = max(1, math.ceil(count / 16))
        rotate_labels = count > 8 or max(len(str(label)) for label in labels) > 12
        for index, (center, label) in enumerate(zip(centers, labels)):
            if index % label_step != 0 and index != count - 1:
                continue
            full_label = str(label)
            label_text = full_label if len(full_label) <= 18 else full_label[:17] + "…"
            elements.append(f'<g><title>{html.escape(full_label)}</title>')
            if rotate_labels:
                elements.append(text(
                    center, top + plot_height + 20, label_text, text_anchor="end",
                    font_family="sans-serif", font_size="11", fill="#586579",
                    transform=f"rotate(-38 {center:.2f} {top + plot_height + 20:.2f})",
                ))
            else:
                elements.append(text(
                    center, top + plot_height + 22, label_text, text_anchor="middle",
                    font_family="sans-serif", font_size="12", fill="#586579",
                ))
            elements.append('</g>')

    # 单序列图例说明汇总口径。
    legend_x, legend_y = width - right - 142, 62
    if chart_type == "bar":
        elements.append(
            f'<rect x="{legend_x}" y="{legend_y - 11}" width="12" height="12" '
            'rx="2" fill="#4778d0"/>'
        )
    elif chart_type == "line":
        elements.append(
            f'<line x1="{legend_x}" y1="{legend_y - 5}" x2="{legend_x + 17}" '
            f'y2="{legend_y - 5}" stroke="#4778d0" stroke-width="3"/>'
        )
        elements.append(
            f'<circle cx="{legend_x + 8.5}" cy="{legend_y - 5}" r="3.5" fill="#4778d0"/>'
        )
    elements.append(text(
        legend_x + 20, legend_y,
        f"{value or '行数'}{aggregation_label if chart_type != 'scatter' else ''}",
        font_family="sans-serif",
        font_size="12", fill="#344054",
    ))
    elements.append("</svg>")
    # SQLite 文本允许 XML 1.0 无法表示的字符，替换后确保 SVG 可独立打开。
    document = "\n".join(elements)
    return re.sub(
        r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", "\ufffd", document
    )


__all__ = ["render_query_chart_svg"]
