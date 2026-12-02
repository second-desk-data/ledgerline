# Ledgerline

Created by Jeremy Nicks, Second Desk.

Ledgerline is my pair of investigator tools built on public business filing records. Both products run on one service, one key store, and one rule set: entities are keyed by filing state plus registration identity plus address of record, a shared name is never treated as the same company, every answer carries the records behind it, and a search that finds nothing says so plainly.

These are entity level tools. They are not people search products and they build no dossiers on individuals.

## The two products

### Ledgerline Entity Risk API

Entity search, entity profiles, entity networks, and named risk signals for fraud investigation, financial crime review, compliance work, and business due diligence. Every risk signal carries the rule that fired, the evidence values, the supporting records, and a source reference for each record, so an investigator can recheck the exact public extract used.

Full documentation: [entity-risk-api/README.md](entity-risk-api/README.md)

Pricing:

* Trial. $0. 25 requests per day. Trial keys expire on the date written into the private key store.
* Investigator. $99 per month. 2,000 requests per month.
* Agency Team. $499 per month. 15,000 requests per month.
* Enterprise. Custom annual contract.

### Ledgerline PI Reports

One request with a company name and state returns a structured JSON report and a printable HTML view for licensed private investigators and other lawful business investigators. If a name and state match more than one distinct registration, the service returns the candidates and does not pick one silently. A report unit is consumed only when a report is delivered.

Full documentation: [pi-reports/README.md](pi-reports/README.md)

Pricing:

* Single Report. $39 per report.
* PI Desk. $149 per month. 5 reports included each month, then $29 per added report.
* PI Firm. $399 per month. 15 reports included each month, then $24 per added report.

## Coverage

The store holds 5,724,302 public business filing records from Colorado, Connecticut, Florida, Iowa, Louisiana, New York, Oregon, and Pennsylvania. The store build time recorded in the data is November 26, 2026. Records are reproduced as filed and can lag the live state registry. The service reports its own live coverage at its health route.

## Key discipline

Ledgerline fails closed. Real keys live only in a private key store supplied outside this repository. This repository ships no usable key. Demo, sample, example, placeholder, and changeme keys never answer traffic. If no valid private key store is live, keyed routes return a closed response and no filing data. Keys are scoped by product and can be scoped to one filing state. Daily, monthly, and report unit quotas are enforced by the service.

## Lawful use

Use Ledgerline for business due diligence and fraud investigation on public entity records. Do not use it for people search, personal dossiers, harassment, or any use that a public entity record does not support. PI Reports includes no driver records, no motor vehicle records, no Social Security numbers, no dates of birth, and no data appended from private sources.

## Honest limits

* Coverage is the eight states in the store. It is not a nationwide registry search.
* Records are as filed and can lag the live registry.
* The store does not carry a normalized officer field, and Ledgerline never calls a registered agent an officer.
* The store does not carry a structured current status field. A status marker is reported only when the filed name itself carries one.
* A shared agent or address can have an ordinary business explanation, including a formation service or shared office.
* No signal is a finding of fraud or wrongdoing.
* No agency use, review, approval, or endorsement is claimed.

## Running the service

Python 3, standard library only.

```bash
export LEDGERLINE_KEYS_FILE=/path/to/private/ledgerline-keys.json
python3 ledgerline/server.py --host 127.0.0.1 --port 8793
```

The two product wrappers serve one surface each:

```bash
python3 entity-risk-api/server.py --port 8793
python3 pi-reports/server.py --port 8794
```

Tests:

```bash
python3 -m pytest tests/
```

## License

MIT License. Copyright Jeremy Nicks. See [LICENSE](LICENSE).

## More from Second Desk

- Data catalog and marketplace, 203,545 listings across 32 families: https://seconddesk.onrender.com
- US business filings API, 5.8 million plus records, plans and keys on the site: https://seconddesk.onrender.com
- Everything I publish, in one place: https://github.com/second-desk-data
