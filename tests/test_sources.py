from datetime import date

import pytest
import responses

from pv_pipeline.http import HttpClient, RetryPolicy
from pv_pipeline.sources import clinicaltrials as ct
from pv_pipeline.sources import openfda as fda

FDA_URL = "https://api.fda.gov/drug/event.json"
CT_URL = "https://clinicaltrials.gov/api/v2/studies"


@pytest.fixture
def http():
    return HttpClient(
        rate_limit_per_min=10_000,
        retry=RetryPolicy(max_attempts=2, base_delay=0.0, max_delay=0.0),
    )


def fda_body(records, total):
    return {"meta": {"results": {"skip": 0, "limit": len(records), "total": total}},
            "results": records}


def event(i):
    return {"safetyreportid": f"R{i}", "receiptdate": "20240115",
            "patient": {"drug": [{"medicinalproduct": "ATORVASTATIN CALCIUM"}]}}


# ---------------------------------------------------------------------------
# openFDA
# ---------------------------------------------------------------------------
def test_search_covers_reported_and_normalized_names():
    search = fda.build_search("atorvastatin")
    assert 'patient.drug.medicinalproduct:"atorvastatin"' in search
    assert 'patient.drug.openfda.generic_name:"atorvastatin"' in search
    assert " OR " in search


def test_search_quotes_multiword_drugs():
    assert '"insulin glargine"' in fda.build_search("insulin glargine")


def test_search_adds_receivedate_window():
    search = fda.build_search("atorvastatin", since=date(2024, 1, 1))
    assert "receivedate:[20240101 TO " in search


@responses.activate
def test_pagination_walks_skip_until_total_reached(http):
    responses.add(responses.GET, FDA_URL, json=fda_body([event(i) for i in range(2)], 3))
    responses.add(responses.GET, FDA_URL, json=fda_body([event(2)], 3))

    pages = list(fda.OpenFdaClient(http).iter_events("atorvastatin", limit=2))

    assert [p.page_number for p in pages] == [1, 2]
    assert sum(len(p.records) for p in pages) == 3
    assert responses.calls[0].request.params["skip"] == "0"
    assert responses.calls[1].request.params["skip"] == "2"


@responses.activate
def test_pagination_stops_on_short_page(http):
    responses.add(responses.GET, FDA_URL, json=fda_body([event(0)], 99))
    pages = list(fda.OpenFdaClient(http).iter_events("atorvastatin", limit=10))
    assert len(pages) == 1
    assert len(responses.calls) == 1


@responses.activate
def test_max_records_caps_the_pull(http):
    responses.add(responses.GET, FDA_URL, json=fda_body([event(i) for i in range(5)], 1000))
    pages = list(fda.OpenFdaClient(http).iter_events("atorvastatin", limit=100, max_records=5))
    assert sum(len(p.records) for p in pages) == 5
    assert responses.calls[0].request.params["limit"] == "5"


@responses.activate
def test_no_matches_404_is_not_an_error(http):
    responses.add(responses.GET, FDA_URL, status=404)
    assert list(fda.OpenFdaClient(http).iter_events("nonexistentdrug")) == []


@responses.activate
def test_limit_is_clamped_to_api_maximum(http):
    responses.add(responses.GET, FDA_URL, json=fda_body([event(0)], 1))
    list(fda.OpenFdaClient(http).iter_events("atorvastatin", limit=99_999))
    assert responses.calls[0].request.params["limit"] == str(fda.MAX_LIMIT)


@responses.activate
def test_api_key_is_sent_when_configured(http):
    responses.add(responses.GET, FDA_URL, json=fda_body([event(0)], 1))
    list(fda.OpenFdaClient(http, api_key="secret").iter_events("atorvastatin"))
    assert responses.calls[0].request.params["api_key"] == "secret"


@responses.activate
def test_stops_at_skip_cap_instead_of_asking_for_a_rejected_page(http):
    """openFDA refuses skip > 25000. Walking past it just earns a 400."""
    page = [event(i) for i in range(1000)]
    responses.add(responses.GET, FDA_URL, json=fda_body(page, 500_000))

    client = fda.OpenFdaClient(http)
    pages = 0
    for _ in client.iter_events("atorvastatin", limit=1000, max_records=None):
        pages += 1
        if pages > 40:
            pytest.fail("iterator did not respect the skip cap")

    max_skip_requested = max(int(c.request.params["skip"]) for c in responses.calls)
    assert max_skip_requested <= fda.MAX_SKIP


def test_extractors():
    assert fda.extract_report_id({"safetyreportid": 12345}) == "12345"
    assert fda.extract_report_id({}) is None
    assert fda.extract_receipt_date({"receiptdate": "20240115"}) == "20240115"
    assert fda.extract_receipt_date({"receivedate": "20230101"}) == "20230101"
    assert fda.extract_receipt_date({}) is None


# ---------------------------------------------------------------------------
# ClinicalTrials.gov
# ---------------------------------------------------------------------------
def study(nct, updated="2024-01-15"):
    return {
        "protocolSection": {
            "identificationModule": {"nctId": nct},
            "statusModule": {"lastUpdatePostDateStruct": {"date": updated, "type": "ACTUAL"}},
        }
    }


def test_advanced_filter_grammar():
    expected = "AREA[LastUpdatePostDate]RANGE[2024-01-01,MAX]"
    assert ct.build_last_update_filter("2024-01-01") == expected
    assert ct.build_last_update_filter(date(2024, 1, 1)).endswith("RANGE[2024-01-01,MAX]")


@responses.activate
def test_token_pagination_follows_next_page_token(http):
    responses.add(
        responses.GET, CT_URL,
        json={"studies": [study("NCT01")], "nextPageToken": "abc", "totalCount": 2},
    )
    responses.add(responses.GET, CT_URL, json={"studies": [study("NCT02")], "totalCount": 2})

    pages = list(ct.ClinicalTrialsClient(http).iter_studies("atorvastatin"))

    assert sum(len(p.records) for p in pages) == 2
    assert "pageToken" not in responses.calls[0].request.params
    assert responses.calls[1].request.params["pageToken"] == "abc"


@responses.activate
def test_pagination_stops_when_token_absent(http):
    responses.add(responses.GET, CT_URL, json={"studies": [study("NCT01")], "totalCount": 1})
    list(ct.ClinicalTrialsClient(http).iter_studies("atorvastatin"))
    assert len(responses.calls) == 1


@responses.activate
def test_page_size_is_always_explicit(http):
    """The API default is 10; forgetting to set it turns one call into hundreds."""
    responses.add(responses.GET, CT_URL, json={"studies": [study("NCT01")]})
    list(ct.ClinicalTrialsClient(http).iter_studies("atorvastatin"))
    assert responses.calls[0].request.params["pageSize"] == str(ct.MAX_PAGE_SIZE)


@responses.activate
def test_page_size_clamped_to_maximum(http):
    responses.add(responses.GET, CT_URL, json={"studies": [study("NCT01")]})
    list(ct.ClinicalTrialsClient(http).iter_studies("x", page_size=99_999))
    assert responses.calls[0].request.params["pageSize"] == str(ct.MAX_PAGE_SIZE)


@responses.activate
def test_updated_since_becomes_an_advanced_filter(http):
    responses.add(responses.GET, CT_URL, json={"studies": [study("NCT01")]})
    list(ct.ClinicalTrialsClient(http).iter_studies("x", updated_since="2025-06-01"))
    assert (
        responses.calls[0].request.params["filter.advanced"]
        == "AREA[LastUpdatePostDate]RANGE[2025-06-01,MAX]"
    )


@responses.activate
def test_empty_result_set_terminates(http):
    responses.add(responses.GET, CT_URL, json={"studies": [], "totalCount": 0})
    assert list(ct.ClinicalTrialsClient(http).iter_studies("x")) == []


def test_ctgov_extractors():
    assert ct.extract_nct_id(study("NCT04")) == "NCT04"
    assert ct.extract_nct_id({}) is None
    assert ct.extract_last_update_raw(study("NCT04", "January 2024")) == "January 2024"
    assert ct.extract_last_update_raw({}) is None
