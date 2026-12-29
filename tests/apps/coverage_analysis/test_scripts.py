"""Tests for Coverage Analysis pure helpers (no live GEE)."""

from unittest.mock import MagicMock, patch

import pytest

from apps.coverage_analysis.components.dashboard.theme import SENSOR_COLORS, SENSOR_LABELS
from apps.coverage_analysis.params import (
    COUNT_BAND_SR,
    LANDSAT_C02_SR,
    LANDSAT_C02_TOA,
    MEASURE_ITEMS,
    NDVI_BANDS_SR,
    NDVI_BANDS_TOA,
    S2_SR_ID,
    S2_TOA_ID,
    SENSOR_ITEMS,
    STATS_ITEMS,
    TEMP_ITEMS,
)
from apps.coverage_analysis.scripts.analysis import (
    MEASURE_BAND,
    MEASURE_REDUCER,
    MEASURE_TYPE,
    build_export_image,
    compose_measure,
    year_windows,
)
from apps.coverage_analysis.scripts.collection_builder import (
    _add_ndvi,
    _landsat_id,
    _t2_id,
    build_asset_name,
    build_collection,
)

OFFERED_SENSORS = [item["value"] for item in SENSOR_ITEMS]


class TestParamsConsistency:
    def test_c02_asset_ids(self):
        for sensor, asset_id in LANDSAT_C02_SR.items():
            assert asset_id.startswith("LANDSAT/")
            assert "/C02/" in asset_id
            assert asset_id.endswith("_L2")
            assert sensor in LANDSAT_C02_TOA

        for asset_id in LANDSAT_C02_TOA.values():
            assert "/C02/" in asset_id
            assert asset_id.endswith("_TOA")

    def test_ndvi_bands_coverage(self):
        assert set(NDVI_BANDS_SR.keys()) == set(NDVI_BANDS_TOA.keys())
        assert "s2" in NDVI_BANDS_SR
        # NDVI bands must be (NIR, RED) tuples
        for bands in NDVI_BANDS_SR.values():
            assert len(bands) == 2
            assert all(isinstance(b, str) for b in bands)

    def test_count_band_sr_covers_sensors(self):
        for sensor in ("l4", "l5", "l7", "l8", "s2"):
            assert sensor in COUNT_BAND_SR

    def test_ui_item_shapes(self):
        for items in (SENSOR_ITEMS, MEASURE_ITEMS, STATS_ITEMS, TEMP_ITEMS):
            for item in items:
                assert "text" in item and "value" in item

    def test_dashboard_has_a_colour_and_label_for_every_offered_sensor(self):
        assert set(SENSOR_COLORS) == set(OFFERED_SENSORS)
        assert set(SENSOR_LABELS) == set(OFFERED_SENSORS)


class TestCollectionBuilderHelpers:
    def test_landsat_id_sr_vs_toa(self):
        assert _landsat_id("l8", sr=True) == "LANDSAT/LC08/C02/T1_L2"
        assert _landsat_id("l8", sr=False) == "LANDSAT/LC08/C02/T1_TOA"

    def test_t2_id_replaces_tier(self):
        assert _t2_id("LANDSAT/LC08/C02/T1_L2") == "LANDSAT/LC08/C02/T2_L2"
        assert _t2_id("LANDSAT/LE07/C02/T1_TOA") == "LANDSAT/LE07/C02/T2_TOA"

    def test_build_asset_name(self):
        name = build_asset_name(
            aoi_name="my area",
            start="2020-01-01",
            end="2020-12-31",
            sensors=["l8", "s2"],
            sr=True,
        )
        assert "my_area" in name
        assert "2020-01-01" in name
        assert "_L8_" in name
        assert "_S2_" in name
        assert name.endswith("_SR")

    def test_build_asset_name_toa(self):
        name = build_asset_name(
            aoi_name="aoi",
            start="2019-01-01",
            end="2019-12-31",
            sensors=["l4"],
            sr=False,
        )
        assert name.endswith("_TOA")
        assert "_L4_" in name

    @pytest.mark.parametrize("sensor", OFFERED_SENSORS)
    def test_asset_name_lists_every_offered_sensor(self, sensor):
        name = build_asset_name(
            aoi_name="aoi", start="2023-01-01", end="2023-12-31", sensors=[sensor], sr=True
        )
        assert f"_{sensor.upper()}_" in name


class TestYearWindows:
    def test_empty_when_invalid_range(self):
        assert year_windows("2020-06-01", "2020-01-01") == []
        assert year_windows("2020-01-01", "2020-01-01") == []

    def test_single_year(self):
        windows = year_windows("2020-01-01", "2020-12-31")
        assert len(windows) == 1
        assert windows[0] == ("2020-01-01", "2020-12-31", 2020)

    def test_crosses_year_boundary(self):
        windows = year_windows("2019-06-01", "2021-03-01")
        # 2019-06-01 -> 2020-01-01 (year=2019)
        # 2020-01-01 -> 2021-01-01 (year=2020)
        # 2021-01-01 -> 2021-03-01 (year=2021)
        assert len(windows) == 3
        assert windows[0] == ("2019-06-01", "2020-01-01", 2019)
        assert windows[1] == ("2020-01-01", "2021-01-01", 2020)
        assert windows[2] == ("2021-01-01", "2021-03-01", 2021)


class TestAnalysisTables:
    def test_measure_band_and_reducer_parity(self):
        assert set(MEASURE_BAND) == set(MEASURE_REDUCER) == set(MEASURE_TYPE)
        for measure, band in MEASURE_BAND.items():
            assert band in ("NDVI", "COUNT")


class FakeImage:
    """One-pixel image that evaluates the few ``ee.Image`` methods ``_add_ndvi`` calls."""

    def __init__(self, bands):
        self.bands = bands

    def select(self, names):
        return FakeImage({name: self.bands[name] for name in names})

    def multiply(self, factor):
        return FakeImage({name: value * factor for name, value in self.bands.items()})

    def add(self, offset):
        return FakeImage({name: value + offset for name, value in self.bands.items()})

    def normalizedDifference(self, names):
        a, b = (self.bands[name] for name in names)
        # Earth Engine masks the pixel when either input is negative.
        return FakeImage({"nd": None if min(a, b) < 0 else (a - b) / (a + b)})

    def rename(self, name):
        return FakeImage({name: next(iter(self.bands.values()))})

    def addBands(self, other):
        return FakeImage({**self.bands, **other.bands})


class FakeBands:
    """Band names of an ``ee.Image``, through the methods the reductions call."""

    def __init__(self, names):
        self.names = names

    def rename(self, name):
        # Earth Engine doesn't raise when it renames an image that has no bands.
        return FakeBands([name] if self.names else [])

    def addBands(self, other, overwrite=False):
        kept = [n for n in self.names if not (overwrite and n in other.names)]
        return FakeBands(kept + other.names)

    def cast(self, types):
        assert list(types) == self.names
        return self

    def updateMask(self, _mask):
        return self

    def clip(self, _geometry):
        return self


class FakeCollection:
    """Dated images; reducing none of them gives an image without bands, as in Earth Engine."""

    def __init__(self, dates):
        self.dates = dates

    def select(self, _band):
        return self

    def map(self, _fn):
        return self

    def filterDate(self, start, end):
        return FakeCollection([d for d in self.dates if start <= d < end])

    def reduce(self, _reducer):
        return FakeBands(["reduced"] if self.dates else [])


class TestYearsWithoutImages:
    """Landsat 8 starts in 2013, so a 2012-2014 range has a year without images."""

    PERIOD = ("2012-01-01", "2014-12-31")

    @pytest.fixture(autouse=True)
    def _fake_ee(self):
        with patch("apps.coverage_analysis.scripts.analysis.ee") as mock_ee:
            mock_ee.Image.constant.side_effect = lambda _value: FakeBands(["constant"])
            yield

    @pytest.fixture
    def landsat_8(self):
        return FakeCollection(["2013-06-01", "2014-06-01"])

    @pytest.mark.parametrize("measure", MEASURE_BAND)
    def test_annual_layers_all_have_a_band(self, landsat_8, measure):
        image, names = compose_measure(
            landsat_8, measure, *self.PERIOD, aoi=MagicMock(), annual=True
        )
        assert names == [f"{measure}_{year}" for year in (2012, 2013, 2014)]
        assert image.names == names

    def test_annual_export_keeps_the_empty_year(self, landsat_8):
        image = build_export_image(
            landsat_8, ["count"], ["annual_exp"], *self.PERIOD, aoi=MagicMock()
        )
        assert image.names == ["pixel_count_2012", "pixel_count_2013", "pixel_count_2014"]


class TestAddNdvi:
    NIR, RED = 0.30, 0.03
    EXPECTED = (NIR - RED) / (NIR + RED)

    @staticmethod
    def _ndvi(sensor, sr, nir, red):
        nir_band, red_band = (NDVI_BANDS_SR if sr else NDVI_BANDS_TOA)[sensor]
        return _add_ndvi(sensor, sr)(FakeImage({nir_band: nir, red_band: red})).bands["NDVI"]

    @staticmethod
    def _landsat_dn(reflectance):
        """Integer stored in a C02 L2 band (USGS: reflectance = DN * 0.0000275 - 0.2)."""
        return round((reflectance + 0.2) / 0.0000275)

    @pytest.mark.parametrize("sensor", LANDSAT_C02_SR)
    def test_landsat_sr_ndvi_is_computed_on_reflectance(self, sensor):
        ndvi = self._ndvi(sensor, True, self._landsat_dn(self.NIR), self._landsat_dn(self.RED))
        assert ndvi == pytest.approx(self.EXPECTED, abs=1e-3)

    @pytest.mark.parametrize("sensor", LANDSAT_C02_TOA)
    def test_landsat_toa_is_already_reflectance(self, sensor):
        assert self._ndvi(sensor, False, self.NIR, self.RED) == pytest.approx(self.EXPECTED)

    @pytest.mark.parametrize("sr", [True, False])
    def test_sentinel_2_has_no_offset_to_remove(self, sr):
        ndvi = self._ndvi("s2", sr, self.NIR * 1e4, self.RED * 1e4)
        assert ndvi == pytest.approx(self.EXPECTED)


class TestBuildCollection:
    """Smoke-test build_collection by patching ee."""

    @patch("apps.coverage_analysis.scripts.collection_builder.ee")
    def test_returns_none_if_no_sensors(self, mock_ee):
        from apps.coverage_analysis.scripts.collection_builder import build_collection

        assert (
            build_collection(
                aoi=MagicMock(), start="2020-01-01", end="2020-12-31", sensors=[], sr=True
            )
            is None
        )

    @patch("apps.coverage_analysis.scripts.collection_builder.ee")
    def test_single_landsat_pipeline_calls(self, mock_ee):
        from apps.coverage_analysis.scripts.collection_builder import build_collection

        result = build_collection(
            aoi=MagicMock(),
            start="2020-01-01",
            end="2020-12-31",
            sensors=["l8"],
            sr=True,
            include_t2=False,
        )
        # Should have constructed an ImageCollection for Landsat 8 C02 L2.
        mock_ee.ImageCollection.assert_any_call("LANDSAT/LC08/C02/T1_L2")
        assert result is not None

    @pytest.mark.parametrize("sr", [True, False])
    @pytest.mark.parametrize("sensor", OFFERED_SENSORS)
    @patch("apps.coverage_analysis.scripts.collection_builder.ee")
    def test_builds_every_offered_sensor(self, mock_ee, sensor, sr):
        result = build_collection(
            aoi=MagicMock(), start="2023-01-01", end="2023-12-31", sensors=[sensor], sr=sr
        )
        if sensor == "s2":
            asset_id = S2_SR_ID if sr else S2_TOA_ID
        else:
            asset_id = _landsat_id(sensor, sr)

        assert result is not None
        mock_ee.ImageCollection.assert_any_call(asset_id)

    @patch("apps.coverage_analysis.scripts.collection_builder.ee")
    def test_landsat_8_and_9_are_both_merged(self, mock_ee):
        build_collection(
            aoi=MagicMock(), start="2023-01-01", end="2023-12-31", sensors=["l8", "l9"], sr=True
        )
        opened = [call.args[0] for call in mock_ee.ImageCollection.call_args_list]
        assert opened == ["LANDSAT/LC08/C02/T1_L2", "LANDSAT/LC09/C02/T1_L2"]
