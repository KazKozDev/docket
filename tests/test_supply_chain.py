from scripts.check_runtime_licenses import violations
from scripts.generate_sbom import build


def test_sbom_marks_runtime_extras_and_vendored_artifacts():
    components = build()["components"]
    scopes = {
        prop["value"]
        for component in components
        for prop in component.get("properties", [])
        if prop["name"] == "docket:dependency-scope"
    }
    assert {"runtime", "optional", "bundled-artifact", "downloaded-on-request"} <= scopes
    artefacts = [c for c in components if c.get("bom-ref", "").startswith("docket-artifact:")]
    scope_of = {
        c["bom-ref"].split(":")[1].split("@")[0]: next(
            p["value"] for p in c["properties"] if p["name"] == "docket:dependency-scope")
        for c in artefacts
    }
    for artifact_id in ("peppol-bis-billing", "factur-x", "uncefact-cii-d16b"):
        assert scope_of[artifact_id] == "downloaded-on-request"
    assert artefacts and all(c["hashes"][0]["alg"] == "SHA-256" for c in artefacts)
    assert all(c["licenses"][0]["license"]["name"] for c in artefacts)


def test_runtime_license_check_rejects_copyleft_only():
    report = [
        {"Name": "ok", "Version": "1", "License": "Apache-2.0"},
        {"Name": "bad", "Version": "2", "License": "GNU LGPL v3"},
    ]
    assert violations(report) == ["bad 2: GNU LGPL v3"]


_BUNDLED = "Copyright (c) SciPy Developers.\n All rights reserved.\n\n Name: libquadmath\n License: LGPL-2.1-or-later\n"


def test_a_notice_about_a_bundled_library_is_not_the_package_licence():
    """scipy puts its whole licence file, bundled notices included, in the
    metadata field; its declared licence is the classifier before it."""
    assert violations([{"Name": "scipy", "Version": "1", "License": "BSD License; " + _BUNDLED}]) == []


def test_a_full_licence_text_is_searched_when_nothing_is_declared():
    package = {"Name": "bad", "Version": "1", "License": "Copyright X\n\nunder the GNU General Public License\n"}
    assert len(violations([package])) == 1


def test_a_declared_copyleft_licence_is_rejected_whatever_text_follows():
    package = {"Name": "bad", "Version": "1", "License": "MIT License; LGPL-3.0; Copyright X\nAll rights reserved\n"}
    assert len(violations([package])) == 1
