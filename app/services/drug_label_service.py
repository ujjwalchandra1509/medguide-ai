"""Cautious per-medication screening of official openFDA label interaction sections."""

from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlencode

import httpx

from app.config import OPENFDA_API_KEY

OPENFDA_LABEL_URL = "https://api.fda.gov/drug/label.json"


def _normalized_name(value: str) -> str:
    value = re.sub(r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|μg|g|ml|mL|%)\b", " ", value, flags=re.IGNORECASE)
    return " ".join(re.findall(r"[a-z0-9]+", value.casefold()))


def _search_term(value: str) -> str:
    without_strength = re.sub(
        r"\b\d+(?:\.\d+)?\s*(?:mg|mcg|μg|g|ml|mL|%)\b",
        " ",
        value,
        flags=re.IGNORECASE,
    )
    return " ".join(re.findall(r"[A-Za-z0-9 -]+", without_strength)).strip()


def _label_names(label: dict[str, Any]) -> list[str]:
    openfda = label.get("openfda") or {}
    if not isinstance(openfda, dict):
        return []
    names = []
    for field in ("generic_name", "brand_name"):
        values = openfda.get(field) or []
        if isinstance(values, str):
            values = [values]
        names.extend(str(value) for value in values)
    return names


def _interaction_text(label: dict[str, Any]) -> str:
    sections = []
    for key, value in label.items():
        if "drug_interaction" not in key.casefold():
            continue
        values = value if isinstance(value, list) else [value]
        sections.extend(str(section).strip() for section in values if str(section).strip())
    return "\n\n".join(dict.fromkeys(sections))


def _source_url(term: str) -> str:
    query = f'(openfda.generic_name:"{term}"+OR+openfda.brand_name:"{term}")'
    return f"{OPENFDA_LABEL_URL}?{urlencode({'search': query, 'limit': 10})}"


async def review_medication_labels(
    medications: list[dict[str, Any]],
    api_key: str | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
) -> dict[str, Any]:
    """Fetch exact-name-matched FDA labels; this is not a pairwise DDI checker."""
    key = OPENFDA_API_KEY if api_key is None else api_key
    results: list[dict[str, Any]] = []
    async with httpx.AsyncClient(timeout=15.0, transport=transport) as client:
        for medication in medications:
            name = str(medication.get("name") or "").strip()
            term = _search_term(name)
            if not term:
                results.append(
                    {
                        "medication": name,
                        "status": "not_checked",
                        "interaction_section": "",
                        "message": "A searchable medication name was not available; no label check was performed.",
                        "source": "openFDA",
                    }
                )
                continue

            query = f'(openfda.generic_name:"{term}"+OR+openfda.brand_name:"{term}")'
            params: dict[str, str | int] = {"search": query, "limit": 10}
            if key:
                params["api_key"] = key
            try:
                response = await client.get(OPENFDA_LABEL_URL, params=params)
                data = response.json()
                if not isinstance(data, dict):
                    raise ValueError("openFDA returned an unexpected response format")
                if response.status_code == 404:
                    error = data.get("error") or {}
                    detail = str(error.get("message") or "") if isinstance(error, dict) else str(error)
                    if "no matches" in detail.casefold() or "not found" in detail.casefold():
                        results.append(
                            {
                                "medication": name,
                                "status": "label_not_found",
                                "interaction_section": "",
                                "message": "No exact-name-matched openFDA label was found; this is not a safety conclusion.",
                                "source": "openFDA",
                                "source_url": _source_url(term),
                            }
                        )
                        continue
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                results.append(
                    {
                        "medication": name,
                        "status": "unavailable",
                        "interaction_section": "",
                        "message": f"openFDA returned HTTP {exc.response.status_code}; no interaction assessment was made.",
                        "source": "openFDA",
                        "source_url": _source_url(term),
                    }
                )
                continue
            except (httpx.RequestError, ValueError) as exc:
                results.append(
                    {
                        "medication": name,
                        "status": "unavailable",
                        "interaction_section": "",
                        "message": f"openFDA label lookup failed ({type(exc).__name__}); no interaction assessment was made.",
                        "source": "openFDA",
                        "source_url": _source_url(term),
                    }
                )
                continue

            labels = data.get("results")
            if not isinstance(labels, list):
                results.append(
                    {
                        "medication": name,
                        "status": "unavailable",
                        "interaction_section": "",
                        "message": "openFDA returned an unexpected label format; no interaction assessment was made.",
                        "source": "openFDA",
                        "source_url": _source_url(term),
                    }
                )
                continue
            exact = [
                label
                for label in labels
                if isinstance(label, dict)
                and _normalized_name(name)
                and _normalized_name(name) in {_normalized_name(label_name) for label_name in _label_names(label)}
            ]
            if not exact:
                results.append(
                    {
                        "medication": name,
                        "status": "label_not_found",
                        "interaction_section": "",
                        "message": "No exact-name-matched openFDA label was found; this is not a safety conclusion.",
                        "source": "openFDA",
                        "source_url": _source_url(term),
                    }
                )
                continue

            label = exact[0]
            matched_names = _label_names(label)
            interaction_section = _interaction_text(label)
            results.append(
                {
                    "medication": name,
                    "label_name": matched_names[0] if matched_names else name,
                    "status": "label_section_found" if interaction_section else "section_not_listed",
                    "interaction_section": interaction_section,
                    "message": (
                        "Official label interaction text is shown below. It is not a confirmed interaction with another prescribed medicine."
                        if interaction_section
                        else "The matched label did not provide a drug-interactions section; this is not a safety conclusion."
                    ),
                    "source": "openFDA",
                    "source_url": _source_url(term),
                }
            )

    statuses = {result["status"] for result in results}
    if "label_section_found" in statuses:
        status = "label_sections_found"
    elif statuses and statuses <= {"unavailable"}:
        status = "unavailable"
    elif results:
        status = "not_confirmed"
    else:
        status = "not_checked"
    return {
        "provider": "openFDA",
        "status": status,
        "scope": "Per-medication FDA label text only; not a comprehensive or pairwise drug-interaction check.",
        "medications": results,
    }
