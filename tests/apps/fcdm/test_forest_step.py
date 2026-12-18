"""Tests for the FCDM forest mask baseline year, which is capped per source."""

import ipyvuetify as v
import pytest
import solara

from apps._commons.datasets import HANSEN_GFC_MAX_LOSS_YEAR, JRC_TMF_VERSION_YEAR
from apps.fcdm.components.forest_step import ForestStep
from apps.fcdm.model import FcdmState
from apps.fcdm.params import FOREST_MAP_MIN_YEAR, forest_map_years

# Roadless reads the TMF band Dec{year + 1}, and the pinned release ends at Dec{version}.
ROADLESS_MAX_YEAR = JRC_TMF_VERSION_YEAR - 1


class TestForestMapYears:
    def test_gfc_reaches_the_pinned_hansen_release(self):
        years = forest_map_years("gfc")
        assert years[0] == HANSEN_GFC_MAX_LOSS_YEAR
        assert years[-1] == FOREST_MAP_MIN_YEAR

    def test_roadless_stops_a_year_before_the_last_tmf_band(self):
        years = forest_map_years("roadless")
        assert years[0] == ROADLESS_MAX_YEAR
        assert years[-1] == FOREST_MAP_MIN_YEAR

    @pytest.mark.parametrize("source", ["no_map", "custom"])
    def test_sources_without_a_year(self, source):
        assert forest_map_years(source) == []


class TestSetForestMap:
    def test_switching_to_roadless_clamps_a_later_year(self):
        state = FcdmState()
        state.forest_map_year.set(HANSEN_GFC_MAX_LOSS_YEAR)

        state.set_forest_map("roadless")

        assert state.forest_map.value == "roadless"
        assert state.forest_map_year.value == ROADLESS_MAX_YEAR

    def test_switching_keeps_a_year_the_source_covers(self):
        state = FcdmState()
        state.forest_map_year.set(2010)

        state.set_forest_map("roadless")
        state.set_forest_map("gfc")

        assert state.forest_map_year.value == 2010

    def test_switching_to_a_source_without_years_keeps_the_year(self):
        state = FcdmState()
        state.forest_map_year.set(HANSEN_GFC_MAX_LOSS_YEAR)

        state.set_forest_map("no_map")

        assert state.forest_map_year.value == HANSEN_GFC_MAX_LOSS_YEAR


def _select(rc, label):
    return rc.find(v.Select, label=label).widget


def _year_values(rc):
    return [item["value"] for item in _select(rc, "Forest mask baseline year").items]


class TestForestStepRender:
    def test_gfc_offers_the_latest_hansen_year(self):
        state = FcdmState()

        _, rc = solara.render(ForestStep(state), handle_error=False)

        assert _year_values(rc)[0] == HANSEN_GFC_MAX_LOSS_YEAR

    def test_choosing_roadless_in_the_ui_clamps_the_year(self):
        state = FcdmState()
        state.forest_map_year.set(HANSEN_GFC_MAX_LOSS_YEAR)
        _, rc = solara.render(ForestStep(state), handle_error=False)

        _select(rc, "Forest mask source").v_model = "roadless"

        assert state.forest_map_year.value == ROADLESS_MAX_YEAR
        year_select = _select(rc, "Forest mask baseline year")
        assert year_select.v_model == ROADLESS_MAX_YEAR
        assert year_select.items[0]["value"] == ROADLESS_MAX_YEAR
