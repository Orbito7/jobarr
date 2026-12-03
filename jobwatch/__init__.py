"""The old name of the job feed, now jobarr.feed. `import jobwatch.x` and
`python -m jobwatch` keep working."""

from jobarr._alias import install

install("jobwatch", "jobarr.feed")
