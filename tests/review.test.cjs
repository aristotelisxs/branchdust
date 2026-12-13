"use strict";

const assert = require("node:assert/strict");
const test = require("node:test");
const {candidates} = require("../integrations/review.cjs");

test("review proposals target added lines and escape mentions", () => {
  const files = [{filename: "service/app.py", patch: "@@ -1,2 +1,3 @@\n same\n-old\n+new\n+more"}];
  const findings = [
    {kind: "code", path: "app.py", line: 1, message: "old untouched"},
    {kind: "code", path: "app.py", line: 2, message: "@team <retired>"},
    {kind: "flag", path: "app.py", line: 2, message: "duplicate"},
    {kind: "error", path: "app.py", line: 3, message: "unrelated"},
  ];
  assert.deepEqual(candidates(findings, files, "service/"), [{
    path: "service/app.py", line: 2, side: "RIGHT",
    body: "**BranchDust** · ＠team &lt;retired&gt;",
  }]);
});
