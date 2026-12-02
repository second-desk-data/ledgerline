# Ledgerline Entity Risk API

Created by Jeremy Nicks, Second Desk.

I built Ledgerline Entity Risk API for fraud investigation, financial crime review, compliance work, and business due diligence on public entity records. It is made for investigators who need to check a company record and see the evidence behind every answer.

This is not a people search product. It does not build dossiers on individuals. It works at the entity level and uses public business filing records only.

## The problem it is built to avoid

Sloppy company research mixes up businesses that happen to share a name. Ledgerline does not do that.

An entity is keyed by filing state plus registration identity plus address of record. Search results that share a name across states or addresses come back as separate distinct entities. They are labeled as separate entities and are never silently merged.

Network links form only on filed identifiers:

* The registered agent as filed.
* The business address of record as filed.
* Officers as filed when the store carries a normalized officer field. The current store does not carry that field, so Ledgerline forms no officer links and says so.

A shared name by itself never forms a network link.

## What each answer carries

Every entity record carries a capsule style source reference with the source name, the source locator when the record carries one, the record identity, an extract hash, and the store retrieval time. The reference is unsigned and is not part of the live Provenance chain. Its job is simple. It lets an investigator recheck the exact public extract used.

Every risk signal carries:

* The named rule that fired.
* A plain rule statement with the threshold or pattern that fired.
* The evidence values used by the rule.
* The supporting records.
* A source reference for each supporting record.
* A confidence statement that says what the evidence does and does not prove.

A signal that cannot point at its records does not ship.

## Coverage

The local store holds 5,724,302 public business filing records from eight states:

* Colorado
* Connecticut
* Florida
* Iowa
* Louisiana
* New York
* Oregon
* Pennsylvania

The store build time recorded in the data is November 26, 2026. Records are reproduced as filed and can lag the live state registry. A result covers only the records and states in the store.

## Endpoints

Send a Ledgerline key in the X-API-Key header.

### Health

GET /health

This public route reports service status, dataset coverage, and whether a valid private key store is live. It does not return filing records.

### Search

GET /v1/entities/search?q=COMPANY+NAME&state=LA&limit=25&offset=0

The state value is optional. Each result is a distinct entity. If nothing matches, the response says no match, names the coverage searched, and does not substitute a similar company.

### Entity profile

GET /v1/entities/{state}/{charter_number}

The profile returns registration facts as filed, the entity identity key, the address of record, registered agent information as filed, the confidence statement, and the source reference.

### Entity network

GET /v1/entities/{state}/{charter_number}/network

The network returns counts and samples for entities that share the registered agent or business address of record in the same filing state. Each link names the filed identifier, the filed value, the two supporting records, and their source references. It also states plainly that a link does not prove common ownership or control.

### Risk signals

GET /v1/entities/{state}/{charter_number}/risk-signals

The named rules are:

* Registered agent concentration. Fires when the exact registered agent as filed reaches the count threshold in the filing state.
* Formation burst at one address. Fires when enough records share the exact business address of record inside a short filing window.
* Same name in many states in a short window. Fires when distinct records with the same normalized name appear in enough states inside the time window. The records stay separate. This is a name and date pattern only, and the response says so.
* Status marker in the filed name. Fires only when the subject record name itself carries a marker such as dissolved. Ledgerline does not invent a current status from a missing field.
* Status marked record and reformation pattern. Fires when a supporting record carries a status marker in its filed name and shares a normalized name, registered agent, or business address of record inside the review window. It is a pattern to verify, not proof of a scheme.

If no rule fires, the response says that no named rule fired on the records found. It lists the rules evaluated and the coverage states. It does not clear the entity.

## Pricing shape

These prices are the product shape coded into the service. Payment links are not live yet.

* Trial. $0. 25 requests per day. Trial keys expire on the date written into the private key store.
* Investigator. $99 per month. 2,000 requests per month.
* Agency Team. $499 per month. 15,000 requests per month.
* Enterprise. Custom annual contract. Custom volume.

Keys are scoped by product and can be scoped to one filing state. Daily and monthly quotas are enforced by the service.

## Key discipline

Ledgerline fails closed.

Real keys live only in a private key store supplied outside this package. The package ships no usable key. Demo, sample, example, placeholder, and changeme keys never answer traffic. If no valid private key store is live, keyed routes return a closed response and no filing data.

An unknown key is refused. A key for the wrong product is refused. A state scoped key is refused outside its state. A valid key with no stated plan limit is treated as a store error, not as an unlimited key.

## Lawful use

Use Ledgerline for business due diligence and fraud investigation on public records. Do not use it for people search, personal dossiers, harassment, or any use that a public entity record does not support.

## Honest limits

* Coverage is the eight states in the local store. It is not a nationwide registry search.
* Records are as filed and can lag the live registry.
* The store does not carry a normalized officer field. Ledgerline does not call a registered agent an officer.
* The store does not carry a structured current status field. Ledgerline reports a status marker only when the filed name itself carries one.
* A shared agent or address can have an ordinary business explanation, including a formation service or shared office.
* No signal is a finding of fraud or wrongdoing.
* No agency use, review, approval, or endorsement is claimed.

## Local run

Set LEDGERLINE_KEYS_FILE to a private key store file, then run:

python3 entity-risk-api/server.py --host 127.0.0.1 --port 8793

Without a valid private key store, the service starts in a closed state for keyed routes.

## More from Second Desk

Second Desk site and catalog: https://seconddesk.onrender.com

The wider Second Desk catalog includes public record datasets, the filings API, MCP servers, and security review tools.
