"use strict";

const fs = require("node:fs");
const path = require("node:path");

function addedLines(patch) {
  const added = new Set();
  let line = 0;
  for (const row of (patch || "").split("\n")) {
    const hunk = row.match(/^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
    if (hunk) {
      line = Number(hunk[1]);
    } else if (line && row.startsWith("+")) {
      added.add(line++);
    } else if (line && row.startsWith(" ")) {
      line++;
    }
  }
  return added;
}

function candidates(findings, files, prefix = "") {
  const changed = new Map(files.map(file => [file.filename, addedLines(file.patch)]));
  const comments = [];
  const seen = new Set();
  for (const {kind, path, line, message, evidence} of findings) {
    if (!["env_var", "code", "flag", "ci_step"].includes(kind) || !path || !line) continue;
    const name = prefix + path;
    if (!changed.get(name)?.has(line) || seen.has(`${name}:${line}`)) continue;
    seen.add(`${name}:${line}`);
    const quote = text => String(text).replace(/[@<>]/g, c => ({
      "@": "＠", "<": "&lt;", ">": "&gt;",
    })[c]);
    comments.push({
      path: name, line, side: "RIGHT",
      body: `**BranchDust** · ${quote(message)}${evidence ? `\n\n${quote(evidence)}` : ""}`,
    });
    if (comments.length === 25) break;
  }
  return comments;
}

async function annotate({github, context, core}) {
  const pull = context.payload.pull_request;
  if (!pull) return;
  const request = {...context.repo, pull_number: pull.number};
  const prefix = path.relative(process.env.GITHUB_WORKSPACE, path.resolve(process.env.BRANCHDUST_SCAN_PATH))
    .split(path.sep).join("/");
  if (prefix === ".." || prefix.startsWith("../")) return;
  const marker = `<!-- branchdust-review:${pull.head.sha} -->`;
  try {
    const reviews = await github.paginate(github.rest.pulls.listReviews, {...request, per_page: 100});
    if (reviews.some(review => review.user?.login === "github-actions[bot]" && review.body?.includes(marker))) return;
    const files = await github.paginate(github.rest.pulls.listFiles, {...request, per_page: 100});
    const report = JSON.parse(fs.readFileSync(process.env.BRANCHDUST_REPORT, "utf8"));
    const comments = candidates(report.findings, files, prefix ? prefix + "/" : "");
    if (comments.length) {
      await github.rest.pulls.createReview({
        ...request, commit_id: pull.head.sha, event: "COMMENT",
        body: `BranchDust found ${comments.length} cleanup candidate(s) on added lines.\n\n${marker}`,
        comments,
      });
    }
  } catch (error) {
    if (error.status === 403 || error.status === 422) {
      core.warning("BranchDust could not annotate the pull request. Check write permissions and diff availability.");
      return;
    }
    throw error;
  }
}

module.exports = annotate;
module.exports.addedLines = addedLines;
module.exports.candidates = candidates;
