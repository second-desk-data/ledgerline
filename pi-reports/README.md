# Ledgerline PI Reports

Created by Jeremy Nicks, Second Desk.

I built Ledgerline PI Reports for licensed private investigators and other lawful business investigators who need a clean company background report from public filing records. One request with a company name and state returns a structured JSON report and a printable HTML view.

The report is about a business entity. It is not a consumer report. It is not a people search product and it does not build a dossier on an individual.

## Entity resolution comes first

Companies get mixed up when a tool treats a shared name as identity. Ledgerline does not do that.

An entity is keyed by filing state plus registration identity plus address of record. Same name entities in different states stay separate. Same name entities at different addresses stay separate. Nothing is silently merged.

If a name and state match more than one distinct registration, the service stops and returns the distinct candidates. The caller can select the right one with a charter number or the address of record. Ledgerline will not guess which company an investigator meant.

Related entities are linked only by a filed identifier:

* Registered agent as filed.
* Business address of record as filed.
* Officers as filed when the store carries a normalized officer field. The current store does not carry that field, so no officer links are formed.

Each link carries the filed value and the supporting records. A link does not prove common ownership or control.

## What the report contains

* Registration facts as filed.
* A fact evidence list. Each fact names the subject record and carries its source reference and the basis for the value.
* Status history that the local data supports. A status marker is reported only when the filed name itself carries one.
* Registered agents as filed.
* Officers as filed when the data carries them. The current store does not carry a normalized officer field, so the report says that plainly and never calls a registered agent an officer.
* Related entity counts and records linked by registered agent or business address of record.
* A signals section using the same named rules as Ledgerline Entity Risk API.
* Coverage, lawful use, and limits.

Every signal carries the named rule, a plain rule statement, the evidence, the supporting records, source references, and a confidence statement. A signal that cannot point at its records does not ship.

If no signal fires, the report says that none of the named rules fired on the records found. That is not a clearance.

If no company matches, the service says no match and names the coverage states. It does not substitute a similar name and it does not guess an affiliation.

## Federal contract footprint

This section is left out of the current report.

The USAspending derived master files on disk are multi gigabyte CSV files without a recipient name index. They are not readily joinable one report at a time without risking slow and unreliable matches. Rather than print a weak match, the report omits the section and states the reason in its limits.

## Request shape

Send a Ledgerline key in the X-API-Key header.

### GET JSON report

GET /v1/reports/business?name=COMPANY+NAME&state=LA&format=json

### GET printable HTML report

GET /v1/reports/business?name=COMPANY+NAME&state=LA&format=html

### POST JSON

POST /v1/reports/business

Content type: application/json

Body fields:

* name
* state
* format, either json or html
* charter_number, optional selector when a name is ambiguous
* address, optional selector using the address of record when a name is ambiguous

### POST simple form

POST /v1/reports/business

Content type: application/x-www-form-urlencoded

Use the same fields as the JSON post.

## Coverage

The local store holds 5,724,302 public business filing records from Colorado, Connecticut, Florida, Iowa, Louisiana, New York, Oregon, and Pennsylvania. The store build time recorded in the data is November 26, 2026.

Records are reproduced as filed and can lag the live state registry. A no match answer covers only this store. It does not prove that a company does not exist in another state, under another filed name, or in a newer registry record.

## Pricing shape

These prices are the product shape coded into the service. Payment links are not live yet.

* Single Report. $39 per report.
* PI Desk. $149 per month. 5 reports included each month, then $29 per added report.
* PI Firm. $399 per month. 15 reports included each month, then $24 per added report.

The monthly included report counts are enforced as report units in the key store. One report unit is consumed only when a report is delivered. A no match response and an ambiguous match response do not consume a report unit. Added report billing needs a live payment system, which is not part of this local build.

## Key discipline

Ledgerline PI Reports shares the Ledgerline key and quota machinery.

Real keys live only in a private key store supplied outside this package. The package ships no usable key. Demo and sample keys never answer traffic. If no valid private key store is live, report routes stay closed. Unknown keys, wrong product keys, expired keys, revoked keys, and out of scope state keys are refused.

## Lawful use

Use this service for business due diligence and fraud investigation on public entity records. Use it only for a lawful purpose that fits the work being done.

Ledgerline PI Reports does not include driver records, motor vehicle records, or similar regulated data. Those records sit behind DPPA and GLBA permissible purpose rules, and a public business filing product has no lawful basis to bundle them without a verified permissible purpose and a separate compliant source.

The service includes no Social Security numbers, no dates of birth, no home address research on individuals, and no data appended from private sources. A business address of record appears only when a public filing itself carries it as the entity address of record.

## Honest limits

* Coverage is the eight states in the local store.
* Records are as filed and can lag the live registry.
* The store does not carry a normalized officer field.
* The store does not carry a structured current status field.
* A shared agent or address can have an ordinary explanation.
* A signal is a lead for review, not a finding of fraud or wrongdoing.
* The federal contract footprint section is omitted for the reason stated above.
* No agency use, review, approval, or endorsement is claimed.

## Local run

Set LEDGERLINE_KEYS_FILE to a private key store file, then run:

python3 pi-reports/server.py --host 127.0.0.1 --port 8794

Without a valid private key store, the service starts in a closed state for keyed routes.

## More from Second Desk

Second Desk site and catalog: https://seconddesk.onrender.com

The wider Second Desk catalog includes public record datasets, the filings API, MCP servers, and security review tools.
