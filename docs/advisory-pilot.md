# Advisory pilot

Invite maintainers of several Python services that use env templates, local
flags, or GitHub Actions. Ask each maintainer to agree to the pilot and choose
which findings or aggregate counts they can share. A local scan needs no
repository access from the BranchDust maintainers.

Have each participant run `branchdust . --json` on a checkout. Use
`branchdust[ci]` if workflow checks are in scope. Review the report without
enabling a CI gate and record any skipped inputs.

For each project, record the BranchDust version, relevant settings patterns,
total findings reviewed, accepted cleanup candidates, incorrect or unsupported
findings, and approximate review time. Ask participants which accepted
findings they already knew about or would have found with their current tools.
Record recurring false positives by lookup pattern or rule. Share source
snippets only when the participant approves a redacted or synthetic example.

Use the results to prioritize a settings or deployment integration only when
it accounts for a recurring gap and can be recognized by a static rule.
Convert representative examples into synthetic regression fixtures. Record
the accepted-finding rate and review time alongside any proposed expansion.
