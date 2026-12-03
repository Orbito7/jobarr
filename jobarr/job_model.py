"""Normalized Job shape and PartialFetch. Standard library only, so plug-ins load in the worker."""

from dataclasses import dataclass


@dataclass
class Job:
    ats: str
    company: str
    company_name: str
    job_id: str
    title: str
    location: str
    url: str
    posted_at: str
    raw: str


class PartialFetch(Exception):
    """A fetch that got some postings but knows the list is incomplete.

    Carries the jobs it did get, so the poller can store them without
    closing the ones that are missing.
    """

    def __init__(self, jobs: list, message: str) -> None:
        super().__init__(message)
        self.jobs = jobs
