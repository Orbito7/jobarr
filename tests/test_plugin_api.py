from jobarr import jd, plugin_api
from jobarr.feed import models


def test_every_name_in_all_exists():
    for name in plugin_api.__all__:
        assert hasattr(plugin_api, name), name


def test_job_is_the_feed_job():
    assert plugin_api.Job is models.Job
    assert plugin_api.PartialFetch is models.PartialFetch


def test_strip_html_matches_the_jd_version():
    src = "<p>A &amp; B</p>\n<p>C</p>"
    assert plugin_api.strip_html(src) == jd._strip_html(src)


def test_http_names_and_plugin_error():
    from jobarr import http
    assert plugin_api.get_json is http.get_json and plugin_api.HttpError is http.HttpError
    assert plugin_api.PluginError("x").status == 400


def test_a_plugin_imports_job_without_the_feed(tmp_path):
    import subprocess
    import sys
    import textwrap
    pkg = tmp_path / "plug"
    pkg.mkdir()
    (pkg / "__init__.py").write_text("from jobarr.plugin_api import Job, PartialFetch\nOK = Job\n")
    code = textwrap.dedent(f'''
        import sys
        sys.modules["jobarr.feed"] = None
        sys.path.insert(0, {str(tmp_path)!r})
        import plug
        from jobarr import job_model
        assert plug.OK is job_model.Job
        assert not [m for m, v in sys.modules.items() if v is not None and m.startswith("jobarr.feed")]
    ''')
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
