"""Import the committed synthetic invoices through the ChangeGuard HTTP API."""

import argparse
import json
import os
import sys
from dataclasses import dataclass
from hashlib import file_digest
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID

import httpx

FIELD_SPECS = {
    "invoice_number": {"evaluator": "exact", "severity": "critical", "required": True},
    "vendor_name": {
        "evaluator": "normalized_string",
        "severity": "high",
        "required": True,
        "case_sensitive": False,
    },
    "invoice_date": {"evaluator": "date", "severity": "high", "required": True},
    "currency": {"evaluator": "exact", "severity": "high", "required": True},
    "subtotal": {"evaluator": "numeric", "severity": "high", "required": True, "tolerance": "0.02"},
    "tax_amount": {
        "evaluator": "numeric",
        "severity": "high",
        "required": False,
        "tolerance": "0.02",
    },
    "total_amount": {
        "evaluator": "numeric",
        "severity": "critical",
        "required": True,
        "tolerance": "0.02",
    },
}


@dataclass(frozen=True)
class Fixture:
    name: str
    pdf: Path
    tags: list[str]
    expected: dict[str, str | None]


class ImportFailure(Exception):
    pass


def read_fixtures(root: Path) -> list[Fixture]:
    root = root.resolve()
    try:
        data = json.loads((root / "ground_truth.json").read_text(encoding="utf-8"))
        if data["dataset"]["synthetic"] is not True or data["dataset"]["case_count"] != 25:
            raise ValueError
        rows = data["cases"]
        if not isinstance(rows, list) or len(rows) != 25:
            raise ValueError
        fixtures = []
        for row in rows:
            path = (root / row["file"]).resolve(strict=True)
            if (
                not path.is_relative_to(root / "pdfs")
                or not path.is_file()
                or path.suffix != ".pdf"
            ):
                raise ValueError
            expected, tags, name = row["expected"], row["tags"], row["name"]
            if (
                not isinstance(expected, dict)
                or set(expected) != FIELD_SPECS.keys()
                or any(
                    value is not None and not isinstance(value, str) for value in expected.values()
                )
                or not isinstance(tags, list)
                or any(not isinstance(tag, str) for tag in tags)
                or not isinstance(name, str)
                or not name
            ):
                raise ValueError
            fixtures.append(Fixture(name, path, tags, expected))
        if (
            len({item.name for item in fixtures}) != 25
            or len({item.pdf for item in fixtures}) != 25
        ):
            raise ValueError
        return fixtures
    except (ValueError, TypeError, KeyError, OSError, RuntimeError):
        raise ImportFailure("Invalid or missing synthetic fixture manifest") from None


def import_fixtures(client: httpx.Client, fixtures: list[Fixture], token: str) -> dict:
    headers = {"Authorization": f"Bearer {token}"}

    def request(method: str, path: str, **kwargs):
        try:
            response = client.request(method, f"/api/v1{path}", headers=headers, **kwargs)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPStatusError as exc:
            raise ImportFailure(
                f"API returned HTTP {exc.response.status_code} for {method} {path}"
            ) from None
        except (httpx.RequestError, ValueError):
            raise ImportFailure(f"API request failed for {method} {path}") from None

    project = None
    completed = {}
    try:
        project = str(
            UUID(
                request(
                    "POST",
                    "/projects",
                    json={
                        "name": "Synthetic invoice fixtures",
                        "description": "25 generated test invoices",
                        "document_type": "invoice",
                    },
                )["id"]
            )
        )
        for fixture in fixtures:
            with fixture.pdf.open("rb") as file:
                doc = request(
                    "POST",
                    f"/projects/{project}/documents",
                    files={"file": (fixture.pdf.name, file, "application/pdf")},
                )
            with fixture.pdf.open("rb") as file:
                if file_digest(file, "sha256").hexdigest() != doc["sha256"]:
                    raise ImportFailure("Uploaded PDF checksum differs from the manifest file")
            row = request(
                "POST",
                f"/projects/{project}/test-cases",
                json={
                    "name": fixture.name,
                    "document_id": doc["id"],
                    "tags": fixture.tags,
                    "expected": fixture.expected,
                },
            )
            if (
                row["tags"] != fixture.tags
                or row["current_expected"]["expected_json"] != fixture.expected
            ):
                raise ImportFailure("API returned inconsistent case data")
            completed[row["id"]] = (fixture.expected, doc["id"])
        payload = {
            "name": "Synthetic invoice baseline",
            "test_case_ids": list(completed),
            "field_specs": FIELD_SPECS,
        }
        dataset = request("POST", f"/projects/{project}/datasets", json=payload)
        identifier = str(UUID(dataset["id"]))
        stored = request("GET", f"/datasets/{identifier}")
        pins = request("GET", f"/datasets/{identifier}/cases")
        if (
            len(pins) != 25
            or stored["case_count"] != 25
            or stored["field_specs"] != FIELD_SPECS
            or {pin["test_case_id"]: (pin["expected_json"], pin["document_id"]) for pin in pins}
            != completed
            or len({UUID(pin["expected_output_id"]) for pin in pins}) != 25
        ):
            raise ImportFailure("Dataset pins differ from the imported fixtures")
        return {"project_id": project, "dataset_id": identifier, "case_count": len(pins)}
    except (
        ImportFailure,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
    ) as exc:
        message = (
            str(exc) if isinstance(exc, ImportFailure) else "Unable to read or verify import data"
        )
        if project is not None:
            raise ImportFailure(
                f"{message}. Completed {len(completed)} cases in project {project}."
            ) from None
        raise ImportFailure(message) from None


def validated_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        if (
            parsed.username is not None
            or not parsed.hostname
            or parsed.query
            or parsed.fragment
            or parsed.path not in ("", "/")
            or (
                parsed.scheme != "https"
                and (
                    parsed.scheme != "http"
                    or parsed.hostname not in ("127.0.0.1", "localhost", "::1")
                )
            )
        ):
            raise ValueError
    except ValueError:
        raise ImportFailure("Use an HTTPS API origin or a local HTTP origin") from None
    return value


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://127.0.0.1:8001")
    parser.add_argument("--fixtures", type=Path, default=Path(__file__).resolve().parent)
    options = parser.parse_args(argv)
    try:
        token = os.environ.get("CHANGEGUARD_TOKEN")
        if not token:
            raise ImportFailure("CHANGEGUARD_TOKEN is required")
        url = validated_url(options.api_url)
        fixtures = read_fixtures(options.fixtures)
        with httpx.Client(
            base_url=url,
            timeout=httpx.Timeout(15, connect=5),
            follow_redirects=False,
            trust_env=False,
        ) as client:
            result = import_fixtures(client, fixtures, token)
        print(json.dumps(result))
        return 0
    except ImportFailure as exc:
        print(exc, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
