# Gold-Set Labeling Guidelines (v1.0)

1. **Selection criteria**: 15 policies spanning all 5 commercial payers (`UHC`, `AETNA`, `CIGNA`, `ANTHEM`, `HUMANA`), 12 distinct clinical topics, and all 4 `coverage_decision` categories (`covered`, `covered_with_criteria`, `not_covered`, `investigational`).
2. **Dual-annotation workflow**: Two independent annotators (`labeler_a`, `labeler_b`) label `coverage_decision` and `prior_auth_required` against the frozen `extraction/schema.json` contract. Inter-rater agreement is measured with Cohen's κ before adjudication.
3. **Adjudication rules**:
   - **Conditional coverage**: If coverage requires BMI thresholds, prior conservative-care failure, specialist evaluation, or accredited facilities, label `covered_with_criteria` (not `covered`).
   - **Partial investigational**: When the primary procedure evaluated by the policy (e.g., broad 51+ gene NGS panels outside companion diagnostics) is explicitly called investigational, label `investigational`.
   - **Prior authorization**: Label `true` only when pre-certification / prior approval is mandatory for the primary service; conditional PA waived for preferred in-network suppliers is adjudicated to `false` unless required for the core tier.
   - **Licensed text prohibition**: Summaries are paraphrased; zero AMA CPT long descriptions or InterQual/MCG text are entered.
4. **Freeze policy**: `gold_set_v1.json` is versioned and never edited reactively to inflate extraction metrics.
