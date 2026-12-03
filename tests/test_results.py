import json

import pytest

from jobarr import results
from jobarr.results import ResultError, read_result, validate_result

OUT = "out/acme-swe-co-op"


def done_result(**overrides):
    data = {
        "status": "done",
        "fit": 7,
        "verdict": "stretch but worth applying",
        "folder": OUT,
        "resume_pdf": "JordanResumeAcmeSWE.pdf",
        "cover_pdf": "JordanCoverLetterAcmeSWE.pdf",
        "report_md": "## Fit Rating: 7/10",
        "questions": ["Have you used Kubernetes outside coursework?"],
        "tracker_row": {
            "date": "2026-10-26",
            "company": "Acme",
            "role": "SWE Co-op",
            "source": "Example Board",
            "posting_id_or_url": "12345",
            "status": "prepared",
            "notes": "fit 7/10 stretch",
        },
    }
    data.update(overrides)
    return data


def test_valid_done_passes():
    data = done_result()
    assert validate_result(data, kind="apply", out_folder=OUT) == data


def test_valid_skipped_with_null_pdfs_passes():
    data = done_result(status="skipped", fit=2, verdict="probably not worth the time",
                       resume_pdf=None, cover_pdf=None, tracker_row=None)
    assert validate_result(data, kind="apply", out_folder=OUT)["status"] == "skipped"


def test_questions_default_to_empty_list():
    data = done_result()
    del data["questions"]
    assert validate_result(data, kind="apply", out_folder=OUT)["questions"] == []


def test_valid_failed_passes_without_fit():
    data = {"status": "failed", "fit": None, "folder": OUT, "resume_pdf": None,
            "cover_pdf": None, "tracker_row": None, "error": "JD file is empty"}
    assert validate_result(data, kind="apply", out_folder=OUT)["error"] == "JD file is empty"


@pytest.mark.parametrize("name", ["../x.pdf", "sub/x.pdf", "a\\x.pdf", "", "x.tex", None,
                                  "JordanResumeAcmeSWE.prev.pdf"])
def test_bad_resume_pdf_raises(name):
    with pytest.raises(ResultError):
        validate_result(done_result(resume_pdf=name), kind="apply", out_folder=OUT)


def test_folder_mismatch_raises():
    with pytest.raises(ResultError, match="folder"):
        validate_result(done_result(folder="out/other"), kind="apply", out_folder=OUT)


@pytest.mark.parametrize("bad", ["done!", None, "DONE"])
def test_bad_status_raises(bad):
    with pytest.raises(ResultError, match="status"):
        validate_result(done_result(status=bad), kind="apply", out_folder=OUT)


@pytest.mark.parametrize("bad", [11, -1, "7", 7.5, True, None])
def test_bad_fit_raises(bad):
    with pytest.raises(ResultError, match="fit"):
        validate_result(done_result(fit=bad), kind="apply", out_folder=OUT)


def test_done_apply_without_tracker_row_raises():
    data = done_result()
    del data["tracker_row"]
    with pytest.raises(ResultError, match="tracker_row"):
        validate_result(data, kind="apply", out_folder=OUT)


def test_revise_with_tracker_row_raises():
    with pytest.raises(ResultError, match="tracker_row"):
        validate_result(done_result(), kind="revise", out_folder=OUT)


def test_revise_with_null_tracker_row_passes():
    data = done_result(tracker_row=None)
    assert validate_result(data, kind="revise", out_folder=OUT)["tracker_row"] is None


def test_questions_must_be_strings():
    with pytest.raises(ResultError, match="questions"):
        validate_result(done_result(questions=[1, 2]), kind="apply", out_folder=OUT)


def test_failed_needs_error():
    data = {"status": "failed", "folder": OUT, "tracker_row": None}
    with pytest.raises(ResultError, match="error"):
        validate_result(data, kind="apply", out_folder=OUT)


def test_non_dict_raises():
    with pytest.raises(ResultError):
        validate_result(["done"], kind="apply", out_folder=OUT)


def test_bad_kind_raises():
    with pytest.raises(ValueError):
        validate_result(done_result(), kind="bogus", out_folder=OUT)


def test_read_result_missing_file(tmp_path):
    with pytest.raises(ResultError, match="no result.json written"):
        read_result(str(tmp_path), OUT, kind="apply")


def test_read_result_bad_json(tmp_path):
    folder = tmp_path / OUT
    folder.mkdir(parents=True)
    (folder / "result.json").write_text("{")
    with pytest.raises(ResultError, match="result.json is not valid JSON"):
        read_result(str(tmp_path), OUT, kind="apply")


def test_read_result_valid(tmp_path):
    folder = tmp_path / OUT
    folder.mkdir(parents=True)
    (folder / "result.json").write_text(json.dumps(done_result()))
    assert read_result(str(tmp_path), OUT, kind="apply")["fit"] == 7


def test_module_is_stdlib_only():
    src = open(results.__file__).read()
    assert "flask" not in src and "jobwatch" not in src


@pytest.mark.parametrize("status", ["skipped", "failed"])
@pytest.mark.parametrize("field", ["resume_pdf", "cover_pdf"])
def test_bad_pdf_name_raises_for_any_status(status, field):
    data = done_result(status=status, tracker_row=None, error="boom",
                       resume_pdf=None, cover_pdf=None)
    data[field] = "../../x.pdf"
    with pytest.raises(ResultError, match=field):
        validate_result(data, kind="apply", out_folder=OUT)


def test_failed_revise_keeping_previous_pdfs_passes():
    data = done_result(status="failed", tracker_row=None, error="tectonic failed")
    assert validate_result(data, kind="revise", out_folder=OUT)["fit"] == 7


@pytest.mark.parametrize("bad", [11, -1, "7", 7.5, True])
def test_failed_bad_fit_raises(bad):
    data = {"status": "failed", "fit": bad, "folder": OUT, "tracker_row": None,
            "error": "boom"}
    with pytest.raises(ResultError, match="fit"):
        validate_result(data, kind="apply", out_folder=OUT)


def test_read_result_undecodable_bytes(tmp_path):
    folder = tmp_path / OUT
    folder.mkdir(parents=True)
    (folder / "result.json").write_bytes(b"\xff\xfe\x00{")
    with pytest.raises(ResultError, match="result.json is not valid JSON"):
        read_result(str(tmp_path), OUT, kind="apply")


def test_read_result_is_a_directory(tmp_path):
    (tmp_path / OUT / "result.json").mkdir(parents=True)
    with pytest.raises(ResultError, match="could not read result.json"):
        read_result(str(tmp_path), OUT, kind="apply")


def test_read_result_permission_denied(tmp_path, monkeypatch):
    folder = tmp_path / OUT
    folder.mkdir(parents=True)
    (folder / "result.json").write_text("{}")

    def deny(*args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr("builtins.open", deny)
    with pytest.raises(ResultError, match="could not read result.json: Permission denied"):
        read_result(str(tmp_path), OUT, kind="apply")


@pytest.mark.parametrize("field", ["company", "role"])
@pytest.mark.parametrize("value", [None, "", "   ", 3, "MISSING"])
def test_done_apply_tracker_row_needs_company_and_role(field, value):
    data = done_result()
    if value == "MISSING":
        del data["tracker_row"][field]
    else:
        data["tracker_row"][field] = value
    with pytest.raises(ResultError, match=field):
        validate_result(data, kind="apply", out_folder=OUT)


GOOD_ADD = {"op": "add", "topic": "cloud", "fact": "No AWS experience."}


def test_revise_done_keeps_clean_memory_updates():
    data = done_result(tracker_row=None, memory_updates=[GOOD_ADD, {"op": "add", "topic": "zzz", "fact": "x"}])
    assert validate_result(data, kind="revise", out_folder=OUT)["memory_updates"] == [GOOD_ADD]


def test_memory_updates_garbage_never_raises():
    data = done_result(tracker_row=None, memory_updates="oops")
    assert validate_result(data, kind="revise", out_folder=OUT)["memory_updates"] == []


def test_apply_result_memory_updates_ignored():
    data = done_result(memory_updates=[GOOD_ADD])
    assert validate_result(data, kind="apply", out_folder=OUT)["memory_updates"] == []


def test_report_md_optional():
    data = done_result()
    del data["report_md"]
    assert validate_result(data, kind="apply", out_folder=OUT) == data
