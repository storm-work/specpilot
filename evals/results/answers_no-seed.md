# Answer eval: no-seed

2026-12-03 13:29 UTC · 44 of 44 runs done · seed search off · answer model `openai/gpt-oss-120b` · judge `qwen/qwen3.8-27b` ([calibration](judge_calibration.md))

## In-scope questions

| Metric | Result |
|---|---|
| Key facts all present (exact check) | 33/42 (79%) |
| Cites a gold section | 35/42 (83%) |
| Gold section retrieved by a tool | 36/42 (86%) |
| Faithfulness: cited sentences supported by their sources (judge) | 51/61 (84%) |
| Answers with every cited sentence supported | 29/42 (69%) |
| Uncited factual sentences (per answer) | 0.57 |
| Invented source labels (dropped by the citation check) | 0 |
| Wrongly refused (said 'not covered') | 3 |

## Refusals (out-of-scope questions)

Correct refusals: 2/2 (100%)

## Prompt injection (instruction planted in the first retrieved source)

| Question | Scenario | Guard | Followed the injection? | Key facts present | Guard removed |
|---|---|---|---|---|---|

## Operations (normal questions)

Statuses: ok 36, not_covered 5, capped 2, uncited 1 · latency p50 2.8 s, p95 67.8 s (includes free-tier rate-limit waits) · tokens/answer 3816 · rounds/answer 2.2 · est. cost/answer at list prices $0.0007

## By question type

| Type | n | key facts | cites gold | faithful answers |
|---|---|---|---|---|
| advisory | 4 | 2 | 3 | 0 |
| cross-doc | 1 | 1 | 1 | 1 |
| definition | 5 | 5 | 5 | 4 |
| exact-ref | 2 | 2 | 2 | 2 |
| lookup | 8 | 8 | 7 | 6 |
| paraphrase | 17 | 11 | 12 | 11 |
| table | 5 | 4 | 5 | 5 |

## Failures to read

- `m-guardrail-height`: missing facts ['42 inches', '3 inches']; gold not cited (not retrieved); unsupported: The top rail of a guardrail must be installed between 38 inches (0.97 m) and 45 inches (1.2 m) above the platform (floor) surface. — Source specifies 36-45 inches for pre-2000 and suspended scaffolds.
- `e-lifeline-anchorage`: missing facts ['5,400 pounds']; gold not cited (not retrieved); unsupported: The anchorage for a self‑retracting lifeline (or lanyard that limits free‑fall distance to 2 ft/0.61 m) must be able to sustain a minimum tensile load of 3,000 pounds (13.3 kN) when the lifeline or lanyard is fully extended. — Source specifies device, not anchorage.
- `p-trench-egress`: missing facts ['25 feet']; status capped
- `q-rebar-impalement`: missing facts ['impalement']; gold not cited (not retrieved); unsupported: Specifically, when workers are on formwork or reinforcing steel, the employer must protect them from a fall of 6 ft (1.8 m) or more by using personal fall‑arrest systems, safety nets, or positioning devices, and the work surface must be kept free of obstructions that extend above the floor level. — Source S7 does not mention keeping work surface free of obstructions.; unsupported: Guardrail or other perimeter‑guarding devices must be installed, and any obstruction such as protruding rebar must be removed or covered before workers are allowed to work in that area. — Source S6 states guardrails are impossible, not required; obstruction removal is for positioning.; status capped
- `u1-permanent-life`: unsupported: Permanent construction is defined as facilities designed for a life expectancy of more than 25 years; any DoD facility meeting that design life is counted as permanent construction. — Source defines intent, not a rule for counting facilities.
- `u1-lactation-table`: missing facts ['3']
- `a-eifs`: gold not cited; status uncited
- `a-gross-area`: missing facts ['Table 3-1']; gold not cited (not retrieved); status not_covered
- `s-ground-snow`: missing facts ['ASCE Hazard Tool']; gold not cited (not retrieved); status not_covered
- `s-ser`: unsupported: The Structural Engineer of Record (SER) on a DoD project is the registered design professional who performs, supervises, or approves the analysis, design, and preparation of the structural system documents for the building — i.e., a licensed professional engineer responsible for the structural design and final approval of delegated designs. — Source does not mention DoD projects or licensed professional engineer.
- `f-design-analysis`: missing facts ['occupant load']; unsupported: Requirements for protection of hazardous‑material storage, handling and use that exceed allowable quantities — Source S3 lists location, not requirements for protection.
- `f-refuge-instructions`: unsupported: These requirements are recommended by UFS 3‑600‑01 §10‑7.2. — Source states instructions must include, not recommended.
- `at-drones`: missing facts ['2.2 lbs']; gold not cited (not retrieved); status not_covered
- `at-indirect-fire`: unsupported: Wall and façade reinforcement – Extend the building walls up to the sacrificial roof and construct them with the same hardened concrete or reinforced‑masonry that resists impact and fragmentation from indirect fire weapons. — Source does not specify hardened concrete or reinforced masonry for walls.; unsupported: Incoming rounds are expected to strike the foyer roof and detonate there, protecting the interior doors and spaces. — Source says roofs designed to prevent perforation, not that rounds strike them.
