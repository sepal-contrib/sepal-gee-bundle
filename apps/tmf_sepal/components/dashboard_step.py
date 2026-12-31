"""Dashboard step: button that opens a large modal with the TMF charts."""

from io import StringIO

import reacton.ipyvuetify as rv
import solara
from reacton import ipyvue

from .dashboard import OverallPie, SummaryCard, YearTrend


def _csv_bytes(rows: list[dict]) -> bytes:
    buf = StringIO()
    buf.write("code,label,area_ha\n")
    for r in rows:
        label = str(r.get("label", "")).replace(",", " ")
        buf.write(f"{r['code']},{label},{r['area_ha']}\n")
    return buf.getvalue().encode("utf-8")


@solara.component
def DashboardStep(state, legend_visible=None, sepal_map=None):
    open_dialog = solara.use_reactive(False)

    rows = state.stats_rows.value
    has_data = bool(rows)

    def _on_open_change():
        if open_dialog.value:
            if legend_visible is not None:
                legend_visible.set(False)
        elif legend_visible is not None and has_data:
            legend_visible.set(True)
        return None

    solara.use_effect(_on_open_change, [open_dialog.value])

    def _auto_open():
        if has_data and not open_dialog.value:
            open_dialog.set(True)

    # Re-open the modal every time fresh stats arrive.
    solara.use_effect(_auto_open, [id(rows) if has_data else None])

    btn = rv.Btn(
        color="primary",
        block=True,
        small=True,
        class_="mt-2",
        disabled=not has_data,
        children=["Open dashboard"],
    )
    ipyvue.use_event(btn, "click", lambda *_: open_dialog.set(True))

    with rv.Dialog(
        v_model=open_dialog.value and has_data,
        on_v_model=open_dialog.set,
        max_width="1400px",
        scrollable=True,
    ):
        with rv.Card():
            with rv.CardTitle(class_="d-flex align-center py-3 px-4"):
                rv.Icon(color="primary", class_="mr-2", children=["mdi-chart-bar"])
                rv.Html(
                    tag="span",
                    class_="text-h6",
                    children=["TMF — Dashboard"],
                )
                rv.Spacer()
                solara.Button(
                    icon_name="mdi-close",
                    icon=True,
                    on_click=lambda: open_dialog.set(False),
                )

            rv.Divider()

            with rv.CardText(class_="pa-4"):
                _DashboardContent(state)


@solara.component
def _DashboardContent(state):
    rows = state.stats_rows.value or []
    request = state.result_request.value
    if request is None:
        return
    tmf_type = request.tmf_type

    with rv.Container(fluid=True, class_="pa-0"):
        SummaryCard(
            rows=rows,
            tmf_type=tmf_type,
            year_start=request.year_start,
            year_end=request.year_end,
        )

        with rv.Row(dense=True, class_="mb-2"):
            if tmf_type in ("CHG", "TRANS"):
                with rv.Col(cols=12):
                    OverallPie(rows, tmf_type)
            else:
                with rv.Col(cols=12, md=5):
                    OverallPie(rows, tmf_type)
                with rv.Col(cols=12, md=7):
                    YearTrend(rows, tmf_type)

        with rv.Row(dense=True, class_="mt-3", justify="end"):
            with rv.Col(cols="auto"):
                with solara.FileDownload(
                    data=lambda: _csv_bytes(state.stats_rows.value or []),
                    filename="tmf_stats.csv",
                    mime_type="text/csv",
                ):
                    solara.Button(
                        label="Download CSV",
                        color="primary",
                        small=True,
                    )
