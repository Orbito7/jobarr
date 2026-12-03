"""Jobarr: a small local dashboard bridging the feed (the job poller) and the resume
tailoring workflow. Read-mostly glue; the only writes are user_status, the
applications table (tracker), and creating JD intake files. Zero AI calls."""

__version__ = "0.1.0"
