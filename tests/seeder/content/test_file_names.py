"""File names the model chooses are cleaned before they reach storage.

The name ends up in the storage path (`<file id>_<name>`), in S3 and in the download.
A slash, a very long name or control characters made the save fail after the edit was
done, so the user got nothing; a copy named like the original was confusing.
"""

import pytest

from kdkp_office import names

EDIT_EXTS = [".docx", ".pptx", ".xlsx"]
ALL_EXTS = [".docx", ".pptx", ".xlsx", ".pdf"]


@pytest.mark.parametrize("ext", ALL_EXTS)
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("Bericht final", "Bericht final"),
        ("../../etc/passwd", "etc-passwd"),
        ("Budget/2026\\Entwurf", "Budget-2026-Entwurf"),
        ('Brief: "Antwort" <an> Frau|Muster?*', "Brief- -Antwort- -an- Frau-Muster"),
        ("Zeile1\nZeile2\tTab\x00", "Zeile1 Zeile2 Tab"),
        ("   Bericht    Nr.   7   ", "Bericht Nr. 7"),
        ("..versteckt", "versteckt"),
    ],
)
def test_names_are_cleaned(ext, raw, expected):
    assert names.clean_file_name(raw + ext, ext) == expected + ext


@pytest.mark.parametrize("ext", ALL_EXTS)
def test_long_names_are_shortened_to_150_bytes_keeping_the_extension(ext):
    name = names.clean_file_name("Ä" * 200 + ext, ext)
    assert name.endswith(ext) and len(name.encode()) <= 150
    assert name[: -len(ext)] == "Ä" * len(name[: -len(ext)])  # cut at a character, not inside one


@pytest.mark.parametrize("ext", ALL_EXTS)
def test_names_with_nothing_left_are_empty(ext):
    assert names.clean_file_name(" /../ " + ext, ext) == ""


@pytest.mark.parametrize("ext", EDIT_EXTS)
def test_edited_copy_names(ext):
    assert names.edited_name(f"Bericht{ext}", "Bericht/neu", ext) == f"Bericht-neu{ext}"
    # Named like the original, or nothing usable: the usual "(bearbeitet)" name.
    assert names.edited_name(f"Bericht{ext}", f"bericht{ext}", ext) == f"Bericht (bearbeitet){ext}"
    assert names.edited_name(f"Bericht{ext}", "///", ext) == f"Bericht (bearbeitet){ext}"
    # A long original still gives a storable name.
    long_name = names.edited_name("x" * 240 + ext, None, ext)
    assert long_name.endswith(f" (bearbeitet){ext}") and len(long_name.encode()) <= 150


@pytest.mark.parametrize("ext", ALL_EXTS)
def test_created_file_names(ext):
    assert names.safe_name("Antwort an: Frau Muster", "dokument", ext) == f"Antwort an- Frau Muster{ext}"
    assert names.safe_name("../", "dokument", ext) == f"dokument{ext}"
    assert names.safe_name(None, "dokument", ext) == f"dokument{ext}"
