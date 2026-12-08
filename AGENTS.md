# OpenSARShip research development instructions

- Treat accepted v0.11.1 canonical reference and original archive hashes as immutable. Do not update a reference to silence a validation failure.
- Only setup_dataset may modify or publish dataset/. Use private staging and preserve prior datasets under archived/recovered_datasets/. Downstream workflows fail closed on source integrity failure.
- Use enhancements/ for generated metadata, ETL, experimental products and future Sentinel-1 assets. Keep operational reports separately; never commit datasets, credentials or generated artifacts.
- Keep AIS and MarineTraffic source classifications and measurements independent; preserve original values, donor provenance and uncertainty. Do not imply label agreement is independent truth.
- Preserve exact frozen TEST IDs and verify constraints. Never reoptimize silently when a prior approved lock exists. Keep all image views of an observation in its split.
- Use shared library implementations for CLI and notebook entry points. Add synthetic regression tests and documentation; run pytest and compileall. Local full-corpus acceptance is separate from CI.
- Version software, scientific references, metadata schemas and benchmark policies independently. New research features increment the minor software version; v1.0.0 requires all intended acceptance gates.
- Do not modify main without explicit authorization; use a feature branch and review.

## Human-Directed Development Policy

The researcher retains final authority over all scientific, architectural, implementation, and release decisions.

### Feature Development

- Do not introduce unsolicited features or unrelated architectural changes.
- Before substantial implementation, explain the proposed design, affected modules, data contracts, dependencies, scientific assumptions, and alternatives.
- Identify any decisions that require researcher approval.
- Implement only the explicitly approved scope.
- Preserve established scientific invariants and backwards compatibility unless a change has been approved.

### Implementation Transparency

For every implemented feature, provide:

- A description of the implementation architecture.
- A list of added, modified, and removed files.
- An explanation of important functions, classes, algorithms, and data structures.
- A description of the data flow and generated artifacts.
- Scientific assumptions, limitations, and unresolved uncertainties.
- Regression tests and local acceptance procedures.

### Execution and Data Protection

- Do not modify the canonical dataset outside the approved dataset preparation workflow.
- Do not alter approved scientific reference fingerprints or frozen experimental memberships.
- Do not delete or overwrite existing research artifacts without explicit authorization.
- Execute substantial pipeline runs only when requested.
- Preserve execution logs and validation evidence.

### Git and Release Management

- Develop on feature or release branches.
- Do not commit, push, merge, or publish without authorization.
- Associate validation evidence with the exact tested commit.
- Do not automatically accept a release based solely on successful software tests.

### Development Completion

A feature is not considered accepted until the researcher has reviewed its implementation, understood its scientific implications, and approved its validation results.

## Terminal Execution Transparency

- Prefer simple, conventional, human-readable terminal commands.
- Execute commands from the repository root unless an alternative working directory is explicitly authorized.
- Explain the purpose, working directory, and exact command before executing nontrivial operations.
- Do not construct encoded commands, dynamically evaluated shell expressions, or unnecessary nested shell invocations.
- Do not attempt alternative execution mechanisms to circumvent denied permissions.
- If an operation is blocked by the sandbox or approval policy, stop and explain the restriction.
- Use the established local validation utility for routine software and scientific testing.
- Do not substitute alternative validation commands without approval.
- Clearly report command completion, exit status, failures, and generated artifacts.
- Do not hide or suppress diagnostic errors.
- Use tools/validate_release.py and native VS Code Tasks for routine testing instead of agent-generated terminal wrappers.
- No remote push-triggered execution on the research workstation. Local execution and public aggregate publication require explicit authorization.
- Never publish raw logs, paths, vessel/observation IDs, source annotations, imagery, credentials or detailed tracebacks. Use the allowlisted publisher.

- Named benchmark variants may be intentionally generated only when explicitly authorized; never modify an existing frozen version. VQA labels preserve source and evidence tier. Do not expose identifiers, paths, target metadata, or inferred TEST labels to the model. Deferred Sentinel-1 recovery and OSSDD remain out of scope.
