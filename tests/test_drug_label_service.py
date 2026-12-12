"""Tests for cautious openFDA per-medication label lookup."""

from __future__ import annotations

import asyncio

import httpx

from app.services.drug_label_service import review_medication_labels


def test_review_returns_exact_matched_label_section_without_pair_claim():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["api_key"] == "server-secret"
        assert "openfda.generic_name" in request.url.params["search"]
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "openfda": {
                            "generic_name": ["acetaminophen"],
                            "brand_name": ["Tylenol"],
                        },
                        "drug_interactions": ["Official label interaction section text."],
                    }
                ]
            },
        )

    result = asyncio.run(
        review_medication_labels(
            [{"name": "Acetaminophen 500mg"}],
            api_key="server-secret",
            transport=httpx.MockTransport(handler),
        )
    )

    assert result["provider"] == "openFDA"
    assert result["status"] == "label_sections_found"
    assert "not a comprehensive or pairwise" in result["scope"]
    medication = result["medications"][0]
    assert medication["status"] == "label_section_found"
    assert medication["interaction_section"] == "Official label interaction section text."
    assert "server-secret" not in medication["source_url"]
    assert "not a confirmed interaction" in medication["message"]


def test_non_exact_label_match_is_not_presented_as_checked_or_safe():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "openfda": {"generic_name": ["acetaminophen and caffeine"]},
                        "drug_interactions": ["Unrelated combination label text."],
                    }
                ]
            },
        )

    result = asyncio.run(
        review_medication_labels(
            [{"name": "acetaminophen"}],
            api_key="",
            transport=httpx.MockTransport(handler),
        )
    )

    assert result["status"] == "not_confirmed"
    assert result["medications"][0]["status"] == "label_not_found"
    assert "not a safety conclusion" in result["medications"][0]["message"]


def test_unavailable_openfda_is_explicitly_not_assessed():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(503)

    result = asyncio.run(
        review_medication_labels(
            [{"name": "acetaminophen"}],
            api_key="",
            transport=httpx.MockTransport(handler),
        )
    )

    assert result["status"] == "unavailable"
    assert result["medications"][0]["status"] == "unavailable"
    assert "no interaction assessment was made" in result["medications"][0]["message"]


def test_missing_label_interaction_section_is_not_interpreted_as_safe():
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"results": [{"openfda": {"generic_name": ["acetaminophen"]}}]},
        )

    result = asyncio.run(
        review_medication_labels(
            [{"name": "acetaminophen"}],
            api_key="",
            transport=httpx.MockTransport(handler),
        )
    )

    assert result["status"] == "not_confirmed"
    assert result["medications"][0]["status"] == "section_not_listed"
    assert "not a safety conclusion" in result["medications"][0]["message"]
