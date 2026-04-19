"""
ACLED integration — replaced by HAPI.

ACLED (Armed Conflict Location & Event Data) requires OAuth credentials and
registration. We now source equivalent conflict event data via HAPI
(UN OCHA Humanitarian API) which needs no credentials and additionally
provides food security, displacement, and refugee data directly relevant
to humanitarian logistics routing.

HAPI worker: ingestion/osint/hapi_worker.py
HAPI docs:   https://hapi.humdata.org/docs

This file is kept as a placeholder. If you specifically need ACLED's
event-level granularity in the future (individual incident locations vs
HAPI's aggregated regional data), implement an AcledWorker here following
the same BaseIngestionWorker pattern as hapi_worker.py. Credentials should
be loaded from settings (ACLED_API_KEY), never hardcoded.
"""
