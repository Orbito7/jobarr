#!/bin/sh
# Poll forever. A failed poll (exit 1: no source succeeded; exit 2: bad
# filters.yml) is logged and the loop carries on.
while :; do
  python -m jobarr.feed --companies /config/companies.yml --filters /config/filters.yml \
    --settings /config/settings.yml poll \
    || echo "$(date -Is) poll failed (exit $?)" >&2
  sleep "${POLL_INTERVAL:-1800}"
done
