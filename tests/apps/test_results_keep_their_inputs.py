"""A computed result keeps the inputs it was built from when the user changes them."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import ipyvuetify as v
import pytest
import solara
from pysepal.solara.components.aoi.aoi_result import AoiResult
from pysepal.solara.notifications import NotificationProvider

from apps.coverage_analysis.components import export_step as coverage_export
from apps.coverage_analysis.components import visualize_step as coverage_viz
from apps.coverage_analysis.model import CoverageState
from apps.fcdm.components import run_step as fcdm_run
from apps.fcdm.model import FcdmState
from apps.fcdm.params import viz_forest_mask
from apps.gfc.components import dashboard_step as gfc_dashboard
from apps.gfc.components import params_step as gfc_params
from apps.gfc.components import results_step as gfc_results
from apps.gfc.model import GfcState
from apps.tmf_sepal.components import export_step as tmf_export
from apps.tmf_sepal.components import params_step as tmf_params
from apps.tmf_sepal.components import stats_step as tmf_stats
from apps.tmf_sepal.model import TmfSepalState
from apps.tmf_sepal.params import TMF_MAX_YEAR, TMF_MIN_YEAR

pytestmark = pytest.mark.asyncio


class App:
    """Renders the steps of an app around fakes and drives them like a user."""

    def __init__(self, state):
        self.state = state
        self.sources = ()
        self.legend = solara.reactive({})
        self.map = MagicMock()
        self.map.add_ee_layer_async = AsyncMock()
        self.gee = MagicMock()
        self.gee.get_info_async = AsyncMock()
        self.rc = None

    def launcher(self, sources, **_):
        self.sources = sources
        return solara.Text("export")

    def render(self, *steps):
        @solara.component
        def Page():
            with solara.Column():
                NotificationProvider()
                for step in steps:
                    step()

        _, self.rc = solara.render(Page(), handle_error=False)

    def hold_map_until(self, event):
        async def _add_layer(*_, **__):
            await event.wait()

        self.map.add_ee_layer_async.side_effect = _add_layer

    def click(self, label):
        self.rc.find(v.Btn, children=[label]).widget.click()

    def texts(self):
        return [
            child
            for kind in (v.ListItemSubtitle, v.ListItemTitle)
            for found in self.rc.find(kind).widgets
            for child in found.children
        ]

    def resolved(self, source_id):
        return next(s for s in self.sources if s.id == source_id).resolve()


async def _until(condition):
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


def _aoi(name):
    return AoiResult(method="DRAW", name=name, feature_collection=MagicMock(name=name))


@pytest.fixture
def make_app():
    apps = []

    def _make(state):
        apps.append(App(state))
        return apps[-1]

    yield _make
    for app in apps:
        if app.rc is not None:
            app.rc.close()


class TestTmf:
    @pytest.fixture
    def app(self, make_app):
        app = make_app(TmfSepalState())
        app.old_aoi, app.new_aoi = _aoi("old"), _aoi("new")
        app.state.aoi.set(app.old_aoi)
        app.state.year_start.set(2005)
        app.state.year_end.set(2010)
        app.compute = MagicMock()
        app.gee.get_info_async.return_value = {"groups": [{"group": 2007, "sum": 12.0}]}
        with (
            patch.object(tmf_params, "build_tmf_image", side_effect=lambda *a: object()),
            patch.object(tmf_stats, "compute_area_stats", app.compute),
            patch.object(tmf_export, "ExportLauncher", app.launcher),
        ):
            app.render(
                lambda: tmf_params.ParamsStep(app.state, app.map, app.gee, app.legend),
                lambda: tmf_stats.StatsStep(app.state, app.gee),
                lambda: tmf_export.ExportStep(app.state, app.gee),
            )
            yield app

    async def _process(self, app):
        app.click("Process & add layer")
        await _until(lambda: app.state.result_image.value is not None)

    def _change_inputs(self, app):
        app.state.aoi.set(app.new_aoi)
        app.state.tmf_type.set("TRANS")
        app.state.year_start.set(1995)
        app.state.year_end.set(2000)

    async def test_export(self, app):
        await self._process(app)
        self._change_inputs(app)

        export = app.resolved("tmf_image")

        assert export.default_name == "tmf_DEG_old_2005_2010"
        assert export.region is app.old_aoi.feature_collection.geometry()
        assert (export.vis_params["min"], export.vis_params["max"]) == (2005, 2010)
        assert app.resolved("tmf_aoi").ee_object is app.old_aoi.feature_collection

    async def test_statistics(self, app):
        await self._process(app)
        self._change_inputs(app)

        app.click("Compute area statistics")
        await _until(lambda: app.state.stats_rows.value)

        image, aoi, tmf_type, *_ = app.compute.call_args.args
        assert image is app.state.result_image.value
        assert aoi is app.old_aoi.feature_collection
        assert tmf_type == "DEG"
        assert [r["label"] for r in app.state.stats_rows.value] == ["2007"]
        assert app.rc.find(v.DataTable).widget.headers[0]["text"] == "Year"
        assert "2005-2010" in app.texts()
        assert "Degraded area" in app.texts()

    async def test_legend_when_inputs_change_during_the_run(self, app):
        release = asyncio.Event()
        app.hold_map_until(release)
        app.click("Process & add layer")
        await _until(lambda: app.map.add_ee_layer_async.called)

        self._change_inputs(app)
        release.set()
        await _until(lambda: app.state.result_image.value is not None)

        assert app.legend.value["gradients"][0]["labels"] == ["2005", "2007", "2010"]

    async def test_statistics_of_a_replaced_layer_are_dropped(self, app):
        await self._process(app)
        release = asyncio.Event()

        async def _slow(_):
            await release.wait()
            return {"groups": [{"group": 2007, "sum": 12.0}]}

        app.gee.get_info_async.side_effect = _slow
        app.click("Compute area statistics")
        await _until(lambda: app.gee.get_info_async.called)

        self._change_inputs(app)
        await self._process(app)
        release.set()
        await _until(lambda: app.rc.find(v.Btn, children=["Compute area statistics"]).widgets)

        assert app.state.stats_rows.value == []

    async def test_transition_map_is_labelled_with_the_whole_record(self, app):
        app.state.tmf_type.set("TRANS")
        app.gee.get_info_async.return_value = {"groups": [{"group": 1, "sum": 12.0}]}
        await self._process(app)
        app.click("Compute area statistics")
        await _until(lambda: app.state.stats_rows.value)

        period = (TMF_MIN_YEAR, TMF_MAX_YEAR)
        assert app.resolved("tmf_image").default_name == "tmf_TRANS_old_{}_{}".format(*period)
        assert "{}-{}".format(*period) in app.texts()
        assert app.rc.find(v.DataTable).widget.headers[0]["text"] == "Class"


class TestGfc:
    @pytest.fixture
    def app(self, make_app):
        app = make_app(GfcState())
        app.old_aoi, app.new_aoi = _aoi("old"), _aoi("new")
        app.state.aoi.set(app.old_aoi)
        app.state.year_start.set(2005)
        app.state.year_end.set(2010)
        app.compute = MagicMock()
        app.gee.get_info_async.return_value = {"groups": [{"group": 7, "sum": 12.0}]}
        with (
            patch.object(
                gfc_params, "classify_gfc", side_effect=lambda *a: MagicMock(name="image")
            ),
            patch.object(gfc_dashboard, "compute_area_stats", app.compute),
            patch.object(gfc_results, "ExportLauncher", app.launcher),
        ):
            app.render(
                lambda: gfc_params.ParamsStep(app.state, app.map, app.gee, app.legend),
                lambda: gfc_results.ResultsStep(app.state, app.map, app.gee),
            )
            yield app

    async def _add_layer(self, app):
        app.click("Add layer")
        await _until(lambda: app.state.result_image.value is not None)

    def _change_inputs(self, app):
        app.state.aoi.set(app.new_aoi)
        app.state.treecover.set(75)
        app.state.year_start.set(2015)
        app.state.year_end.set(2020)

    async def test_export(self, app):
        await self._add_layer(app)
        self._change_inputs(app)

        export = app.resolved("gfc_classified")

        assert export.default_name == "gfc_30_2005_2010"
        assert export.region is app.old_aoi.feature_collection.geometry()
        assert app.resolved("gfc_aoi").ee_object is app.old_aoi.feature_collection

    async def test_statistics(self, app):
        await self._add_layer(app)
        self._change_inputs(app)

        app.click("Compute & show dashboard")
        await _until(lambda: app.state.stats_rows.value)

        assert app.compute.call_args.args[1] is app.old_aoi.feature_collection
        assert "2005-2010" in app.texts()
        assert "30%" in app.texts()

    async def test_a_new_layer_clears_the_old_statistics(self, app):
        await self._add_layer(app)
        app.click("Compute & show dashboard")
        await _until(lambda: app.state.stats_rows.value)

        self._change_inputs(app)
        await self._add_layer(app)

        assert app.state.stats_rows.value == []


class TestCoverage:
    @pytest.fixture
    def app(self, make_app):
        app = make_app(CoverageState())
        app.old_aoi, app.new_aoi = _aoi("old"), _aoi("new")
        app.state.aoi.set(app.old_aoi)
        app.gee.get_info_async.return_value = 3
        app.build = MagicMock()
        compose = MagicMock(return_value=(MagicMock(), ["pixel_count_total"]))
        with (
            patch.object(coverage_viz, "build_collection", MagicMock()),
            patch.object(coverage_viz, "compose_measure", compose),
            patch.object(coverage_export, "build_export_image", app.build),
            patch.object(coverage_export, "ExportLauncher", app.launcher),
        ):
            app.render(
                lambda: coverage_viz.VisualizeStep(app.state, app.map, app.gee, app.legend),
                lambda: coverage_export.ExportStep(app.state, app.gee),
            )
            yield app

    def _change_inputs(self, app):
        app.state.aoi.set(app.new_aoi)
        app.state.start_date.set("2022-01-01")
        app.state.end_date.set("2023-12-31")
        app.state.sensors.set(["s2"])
        app.state.surface_reflectance.set(False)
        app.state.measure.set("ndvi_median")

    async def test_export(self, app):
        app.click("Show on map")
        await _until(lambda: app.state.result_image.value is not None)
        self._change_inputs(app)
        app.state.stats.set(["all"])

        export = app.resolved("coverage_composite")

        assert export.default_name == "coverage_old_2020-01-01_2020-12-31_L8_SR"
        assert export.region is app.old_aoi.feature_collection.geometry()
        built = app.build.call_args.kwargs
        assert (built["start"], built["end"]) == ("2020-01-01", "2020-12-31")
        assert built["aoi"] is app.old_aoi.feature_collection
        # The export options are not inputs of the collection, so they stay live.
        assert built["stats"] == ["all"]

    async def test_legend_when_inputs_change_during_the_run(self, app):
        release = asyncio.Event()
        app.hold_map_until(release)
        app.click("Show on map")
        await _until(lambda: app.map.add_ee_layer_async.called)

        self._change_inputs(app)
        release.set()
        await _until(lambda: app.state.result_image.value is not None)

        gradient = app.legend.value["gradients"][0]
        assert gradient["title"] == "Cloud-free pixel count"
        assert gradient["labels"] == ["0", "100"]


class TestFcdm:
    async def test_export(self, make_app):
        app = make_app(FcdmState())
        old_aoi = _aoi("old")
        app.state.aoi.set(old_aoi)
        app.state.sensors.set(["l8"])
        images = ("delta_rnbr", "delta_rnbr_raw", "reference_rnbr", "analysis_rnbr", "forest_mask")
        result = SimpleNamespace(forest_mask_display=None, **{k: MagicMock() for k in images})
        with (
            patch.object(fcdm_run, "run_fcdm", return_value=result),
            patch.object(fcdm_run, "ExportLauncher", app.launcher),
        ):
            app.render(lambda: fcdm_run.RunStep(app.state, app.map, app.gee))
            app.click("Run FCDM")
            await _until(lambda: app.state.result.value is not None)

            app.state.aoi.set(_aoi("new"))
            app.state.reference_start.set("2018-01-01")
            app.state.analysis_end.set("2020-12-31")
            app.state.set_forest_map("roadless")

            export = app.resolved("forest_mask")

        assert export.default_name == "fcdm_2024-2024_2025-2025_forest_mask"
        assert export.region is old_aoi.feature_collection.geometry()
        assert export.vis_params["palette"] == viz_forest_mask("gfc")["palette"]
