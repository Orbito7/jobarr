"""Generic file names: no job-site rules."""

import pytest

from jobarr.names import file_stem


@pytest.mark.parametrize("org,title,want", [
    ("Acme Robotics Inc", "Software Developer Co-op", "AcmeRoboticsSD"),
    ("Acme Robotics (ARX)", "Data Intern", "ARXD"),
    ("Globex Imaging Ltd.", "Junior Firmware Engineer", "GlobexImagingJFE"),
    ("", "", None),
])
def test_file_stem(org, title, want):
    assert file_stem(org, title) == want


def test_file_stem_has_no_job_site_rules():
    assert file_stem("Acme", "Data Analyst (REF-0001)") == "AcmeDAR0"
