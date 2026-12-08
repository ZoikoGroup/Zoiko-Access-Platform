# Requirements matrix: the 95 "not built" rows, re-checked (8 December 2026)

This is a reading of the code and tests, not an independent review. "Not built" rows were checked by
searching the code and test names and reading the likely ones; a row may still turn out to be built.
The "partly" rows already there before today have **not** been re-checked.

| Result | Rows |
|---|---|
| Already built: now **met** | 4 |
| Partly built: now **partly** | 24 |
| Not built, and the application can be extended to do it | 25 |
| Not built: needs cloud, a second region or operations work | 37 |
| Not built: needs somebody outside | 2 |
| Not built: the thing it tests is not offered (a product decision) | 3 |

The matrix is now 113 met, 218 partly, 67 not built.

## To build (25)

| Row | Requirement | What it would take |
|---|---|---|
| GHE-06 AT-10 | High probabilistic score but source rejects assignment | matching must obey a source system's refusal |
| GHE-06 AT-11 | Patient ID from incorrect assigning authority | check which authority issued a patient ID |
| GHE-08 AT20 | Critical event routing without active partner protocol blocked. | no critical routing without an agreed partner protocol |
| GHE-08 AT22 | Provider duty roster absent blocks clinical-critical configuration. | require a clinic duty rota before critical alerts are configured |
| GHE-08 AT23 | Unsupported critical-result parsing disables content-based priority. | no priority from content that cannot be parsed (check first: unreadable messages are already held) |
| GHE-08 AT37 | Country-specific adverse event time limits are configurable/tested. | adverse-event time limits per country |
| GHE-08 AT40 | Affected provider receives acknowledgment-required incident notice. | tell an affected clinic about an incident and require acknowledgement |
| GHE-08 AT44 | Invalid terminology/unit conversion blocks downstream clinical use. | refuse invalid unit or terminology conversions |
| GHE-08 AT50 | Go-live dossier fails when one safety-critical integration test fails. | a failed safety test result fails the go-live record |
| GHE-08 AT54 | Incident/requalification triggers required postmarket follow-up. | follow-up task after an incident |
| GHE-13 T-11 | Partner whose read scope exists but lacks relationship/purpose cannot fetch patient resources. | partner reads need a relationship and a purpose (check first: the public API holds no patient data) |
| GHE-13 T-27 | FHIR and source identifier collisions cannot cross-link two patients. | identifier collisions must not link two patients |
| GHE-13 T-53 | Expired connector certificate produces alert and predictable fail-safe degradation. | alert on an expiring partner certificate |
| GHE-16 TC39 | No usable digital channel / disability access needs | patients with no usable digital channel, and access needs |
| GHE-16 TC57 | Map FHIR CommunicationRequest to dispatched intent | FHIR CommunicationRequest |
| GHE-16 TC58 | Import partner Communication delivery fact | import a partner's delivery fact |
| GHE-16 TC59 | Connector loses source event correlation | keep the source event link through a connector |
| GHE-18 C-07 | Region becomes read-only -> Uncertain writes denied, old state explicitly read-only. | a read-only mode |
| GHE-18 E-02 | HTTP 200 with invalid patient-scoped result -> SLI counts failed correctness/safety transaction. | count wrong answers, not only errors, as failures |
| GHE-18 E-06 | Logs lack actor/correlation for a privileged disclosure -> Audit completeness failure blocks signoff. | block sign-off when audit entries lack who or why |
| GHE-18 E-07 | Nonurgent partner delay removed from SLI without agreement -> Configuration test fails and records definition change. | record changes to what a service level counts |
| GHE-18 G-06 | Security incident and critical clinical hazard coincide -> Both owners engaged; clinical veto remains independent. | bring both security and clinical owners into one incident |
| GHE-18 G-07 | False monitoring all-green while user journey fails -> Synthetic UX failure triggers incident. | scripted user journeys that open incidents |
| GHE-18 G-09 | Partner contract SLO breached but platform SLO green -> Partner incident raised, separately reported. | report a partner's service level separately |
| GHE-18 H-09 | Clinical priority feature with unapproved RTO -> Release veto. | no release without an approved recovery time |

## Already built (4)

| Row | Requirement | Evidence |
|---|---|---|
| GHE-06 AT-16 | Minor age threshold changes under market rule | The age of majority is set per country and the clinic's country decides it; a child who comes of age has a parent's or guardian's access suspended (test_family_access.py). |
| GHE-08 AT28 | Patient release forbidden before applicable provider review policy. | A patient cannot read a partner's result values until a doctor has reviewed that version, and a correction waits for review again (test_exchange.py). |
| GHE-18 B-07 | Regional support session exceeds TTL -> Session revoked and logged locally. | Zoiko support access is granted for a few minutes with the customer's approval, ends by itself, later looks are refused, and every look is on the customer's own audit record (test_support_access.py, DEV-381). |
| GHE-18 E-03 | 30-day error budget exhausted -> Risky releases paused under approved policy. | A used-up 30-day error budget holds every release until it recovers; a safety officer may override it for one release with a reason (test_error_budget.py, DEV-388). |

## Partly built (24)

| Row | Requirement | What exists, and what does not |
|---|---|---|
| GHE-04 AT-04 | Missing licensing/legal entity blocks regulated service regardless of approved billing. | A service is refused unless a signed country pack with its legal evidence switches it on (test_capability_gate.py). No licence or legal entity is recorded as such. |
| GHE-04 AT-05 | Provider license expired or scoped to wrong subregion blocks clinical handoff. | An expired qualification counts for nothing and a withdrawn privilege stops bookings (test_qualifications.py, test_switchable_and_followups.py). Subregions are not modelled and clinical handoffs do not check them. |
| GHE-04 AT-22 | Any unapproved cross-cell payload movement is rejected and locally audited. | One region only: no customer, pack or outgoing address outside the allowed countries, and nothing is routed across regions (test_residency.py, test_prohibitions.py). There is no second cell to refuse or to audit. |
| GHE-04 AT-26 | Restricted country pack cannot access connector in another market. | A pack for another country counts for nothing, and a real partner system needs a signed pack for the customer's country (test_capability_gate.py, test_partner_pack_gate.py). |
| GHE-04 AT-27 | Missing partner contract or disabled gateway blocks service with correct user notice. | A partner cannot go live before Zoiko records its checks, including a signed contract (test_partner_checklist.py). The notice shown to users is not specific to a missing contract. |
| GHE-04 AT-34 | Market claims in UI/marketing API cannot exceed approved capability set. | The apps are told what a market has switched off so they can hide it, and the server refuses it (test_capability_gate.py). Marketing material is outside the system. |
| GHE-08 AT36 | Unsigned/modified manifest rejected on regional startup. | A pack marked signed or edited by hand switches nothing on (test_pack_signing.py). Packs are checked when read, not at a regional start-up. |
| GHE-08 AT46 | Local language warning validated for approved deployment language. | A pack whose default language is not English cannot be signed without emergency wording in it and the clinical evidence (test_emergency_wording.py, DEV-591). Other warnings are not covered. |
| GHE-12 WF-T34 | Closure export requested by employer without clinical disclosure rights. | An employer never receives a person's health information (test_prohibitions.py, test_programme.py). There is no closure export to request. |
| GHE-12 WF-T46 | Remote cancellation not acknowledged. | A cancellation the booking system may not know about stays on the clinic's work queue until a person confirms it (test_cancel_partner.py, DEV-589). No cancel message is sent to the system. |
| GHE-12 WF-T50 | Cross-border receiver is unapproved while source is valid. | Only approved outgoing addresses are used, and none outside the allowed countries (test_egress.py, test_residency.py). A receiving organization's own approval is not modelled. |
| GHE-13 T-09 | Interactive OAuth flow enforces PKCE and exact registered redirect URI. | Single sign-on uses PKCE and a one-time state when Zoiko signs people in through an outside provider (test_sso.py). Zoiko offers no interactive OAuth flow of its own. |
| GHE-13 T-15 | Embedded SDK source and sample apps contain no long-lived production secret. | Every commit is scanned for secrets in the build (CI, gitleaks). There is no embedded SDK or sample app to check. |
| GHE-13 T-16 | Cross-border API request is denied without explicit GHE-04/05 transfer authority. | No outgoing destination outside the allowed countries (test_residency.py). There is no cross-border transfer authority to record, because no transfer is allowed. |
| GHE-13 T-31 | Drug/pharmacy and payer transactions cannot be enabled absent approved local license/profile/contract. | A laboratory or pharmacy cannot go live before identity, contract and security checks are recorded (test_partner_checklist.py). Payers and local licences are not covered. |
| GHE-13 T-45 | Missing or failed clinical hazard test blocks activation for affected feature. | A hazard cannot be accepted without a verified control naming a test that exists, and a test that disappears shows as a gap (test_hazard_controls.py). A failing test does not itself switch a feature off. |
| GHE-18 B-03 | Signed binary but absent SBOM -> Mandatory artifact attestation gate blocks promotion. | The build produces a software bill of materials for every run (CI). Nothing blocks a deployment that lacks one. |
| GHE-18 C-05 | Patient wrong-recipient event observed -> Containment and CSO escalation; do not deliver/release. | A reported wrong recipient cancels what is waiting, withdraws the address and opens a safety incident (test_contact_problems.py), which goes to whoever is on call. It is not sent to a named clinical safety officer. |
| GHE-18 D-02 | Restore copy lacks decryption key -> Exercise fails rather than claiming recoverability. | The recovery drill script fails if encrypted names do not decrypt after a restore (scripts/recovery_drill.py). It is run by hand on one machine. |
| GHE-18 D-09 | DR restore drill passes infrastructure but queue state missing -> Exercise fails clinical/workflow readiness. | The recovery drill script compares every table's row count, queues included (scripts/recovery_drill.py). It does not check that waiting work can resume. |
| GHE-18 E-08 | Alert storm repeats identical pages -> Dedup and escalation still preserve safety signal. | An error-budget alert pages once a day and resolves when it clears (test_providers.py). Other alerts are not grouped. |
| GHE-18 F-07 | Feature flag enabled in unlicensed market -> Regional policy overrides flag and blocks feature. | What a customer's market has not switched on is refused whatever the app asks, and a real server must enforce it (test_capability_gate.py). There are no separate feature flags. |
| GHE-18 G-03 | PSP callback state unknown -> No duplicate capture, separate Finance reconciliation. | An unknown payment answer leaves the bill open and asking again uses the same key, so nothing is charged twice (test_payments.py). There is no separate finance reconciliation. |
| GHE-18 G-05 | Cloud console outage prevents admin access -> Offline local runbook and contacts accessible. | Runbooks are files in the repository (docs/runbooks). There is no offline copy of contacts. |

## Needs cloud, a second region or operations work (37)

Zoiko runs in one region by decision (DEV-418). The repository holds deployment files for AWS and
Google Cloud, but nothing here has been checked against a running cloud.

| Row | Requirement |
|---|---|
| GHE-04 AT-18 | Loss of global control plane does not create new entitlements. |
| GHE-04 AT-23 | Source and receiving jurisdictions each independently approve authorized transfers. |
| GHE-04 AT-32 | Regional restore replays same signed policy and cannot revert to obsolete permissions. |
| GHE-06 AT-29 | Overseas support session without transfer authorization |
| GHE-06 AT-30 | Cross-cell referral missing source consent/authority where relevant |
| GHE-06 AT-32 | Unapproved regional instance receives global tenant metadata |
| GHE-08 AT26 | Network partition enters audited safe degraded state. |
| GHE-12 WF-T49 | Same reference identifier exists in another region. |
| GHE-12 WF-T52 | Regional failure triggers failover to unauthorized region. |
| GHE-13 T-40 | Regional cell failure recovers inbox/outbox and events without unauthorized cross-region copying. |
| GHE-16 TC08 | Unapproved overseas backup vendor failover |
| GHE-16 TC48 | Failover proposed to unapproved geographic zone |
| GHE-18 A-01 | Unsigned country pack in cell manifest -> Provision is refused and leaves no active secrets. |
| GHE-18 A-02 | Cell requested in unapproved geographic location -> Fail closed; policy reason and approval missing are explicit. |
| GHE-18 A-05 | Regional account project state opened by global deployer -> Access denied unless delegated, time-bound regional grant. |
| GHE-18 A-06 | Cloud IaC plan adds wide public egress -> Policy-as-code blocks merge/apply. |
| GHE-18 A-07 | Manual prod security group drift -> Drift detection alerts and generates remediation ticket. |
| GHE-18 A-08 | Region failover points to another country with no clearance -> Failover prevented; continuity channel engaged. |
| GHE-18 A-09 | Production data copied to synthetic staging -> Data scanner rejects and quarantines. |
| GHE-18 A-10 | Cell decommissioned with open legal holds -> Deletion denied; retain evidence and hold state. |
| GHE-18 B-01 | Expired regional deploy credential -> Build/deploy rejected with diagnostic. |
| GHE-18 B-02 | Untrusted container digest -> Admission gate denies deployment. |
| GHE-18 B-09 | Unapproved infrastructure drift during release -> Release held pending reconciliation. |
| GHE-18 B-10 | Cloud vendor outage affects KMS -> Safe fail-closed with visible protected queue backlog. |
| GHE-18 D-03 | PITR restores to time beyond actual log coverage -> Measured RPO gap reported; objective fails if out of bounds. |
| GHE-18 D-04 | DR target has weaker patient data residency policy -> Failover veto. |
| GHE-18 D-05 | Split brain DB promotion attempted -> Quorum/durable fence prevents divergent writers. |
| GHE-18 D-07 | Backup includes data under expiring retention category -> Retention/legal hold-aware lifecycle applied. |
| GHE-18 D-10 | Full cell deletion before obligations and exports resolved -> Decommission remains HOLD with evidence. |
| GHE-18 F-01 | Canary reports safety sentinel violation -> Deployment halts even if CPU and latency healthy. |
| GHE-18 F-02 | Country pack version drift between gateways -> Feature denial; synchronize/rollback to approved version. |
| GHE-18 F-09 | Canary exceeds capacity envelope -> Auto pause and capacity investigation. |
| GHE-18 G-04 | Multiple simultaneous outages hit same cell -> Incident commander prioritizes safety/data isolation. |
| GHE-18 H-01 | Approved launch estimate multiplied by stress burst -> Cell maintains tested essential safety functions or controlled degradation. |
| GHE-18 H-02 | Budget cap hits during urgent workload -> Safety-critical processing not hard-stopped by cost automation. |
| GHE-18 H-03 | Cost tag embeds subject/diagnosis -> Tagging policy rejects sensitive data. |
| GHE-18 H-04 | Regional metering records wrong currency -> FinOps aggregation quarantines inconsistent units. |

## Needs somebody outside (2)

| Row | Requirement | Why |
|---|---|---|
| GHE-13 T-64 | Final production evidence includes independent partner test proof, security signoff and clinical safety signoff when applicable. | needs an independent partner test and signed security and safety reviews |
| GHE-16 TC56 | Partner vendor subprocessor changed unapproved | needs the vendor to declare its subprocessors |

## Not offered (3)

| Row | Requirement | Why |
|---|---|---|
| GHE-13 T-28 | DICOM UIDs, study identity and version are verified before viewing or forwarding imaging evidence. | there is no medical imaging |
| GHE-16 TC16 | Mass send with one unapproved recipient in batch | there is no mass sending |
| GHE-16 TC51 | Patient withdraws optional marketing consent | there is no marketing |
