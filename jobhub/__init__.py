"""The old name of jobarr. `import jobhub.x` and `python -m jobhub.x` keep working."""

from jobarr._alias import install

install("jobhub", "jobarr")
