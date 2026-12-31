import assert from "node:assert/strict";
import test from "node:test";
import {
  actionsCsv, filterActions, isActionExportList, sameExportActions,
} from "../frontend/src/features/knowledge/actionExport.ts";

const action = (changes = {}) => ({
  id: 7, title: "Fictional tray check", description: "Check the training tray.",
  status: "open", assignee: null, ...changes,
});

test("filter matches title or description and status using visible row order", () => {
  const first = action();
  const second = action({ id: 8, title: "Review labels", description: "Training only", status: "done" });
  assert.deepEqual(filterActions([first, second], "  TRAINING  ", "all"), [first, second]);
  assert.deepEqual(filterActions([first, second], "review", "done"), [second]);
  assert.deepEqual(filterActions([first, second], "training", "doing"), []);
});

test("CSV preserves UTF-8, quotes, commas and line breaks and excludes internal fields", () => {
  const row = action({
    title: 'Fictional café, "tray"', description: "Line one\r\nLine two",
    id: 847, citation: 399, org: "Not exported", quote: "Not exported",
  });
  assert.equal(actionsCsv([row]),
    '"Title","Description","Status","Assignee"\r\n' +
    '"Fictional café, ""tray""","Line one\r\nLine two","open",""\r\n');
});

test("all CSV columns neutralize spreadsheet formulas and leading controls", () => {
  assert.equal(actionsCsv([action({
    title: '=HYPERLINK("https://example.invalid")', description: " \u200b+1",
    status: "@SUM(1,2)", assignee: "\t－1",
  })]), '"Title","Description","Status","Assignee"\r\n' +
    `"'=HYPERLINK(""https://example.invalid"")","' \u200b+1","'@SUM(1,2)","'\t－1"\r\n`);
  assert.match(actionsCsv([action({ title: "-1", assignee: "\rAlice" })]), /"'\-1".*"'\rAlice"/s);
});

test("fresh rows must match visible identity, order and exportable values", () => {
  const first = action();
  const next = action({ id: 8 });
  assert.ok(isActionExportList([first, next]));
  assert.equal(isActionExportList([action({ status: "invalid" })]), false);
  assert.equal(isActionExportList([action({ id: "7" })]), false);
  assert.ok(sameExportActions([first], [action({ citation: 12 })]));
  assert.equal(sameExportActions([first, next], [next, first]), false);
  assert.equal(sameExportActions([first], [action({ assignee: "Synthetic owner" })]), false);
  assert.equal(sameExportActions([first], []), false);
});

test("empty or over-limit exports fail instead of producing partial CSV", () => {
  assert.throws(() => actionsCsv([]), /no matching actions/);
  assert.throws(() => actionsCsv(Array(501).fill(action())), /500 actions/);
  assert.throws(() => actionsCsv([action({ title: "x".repeat(2001) })]), /too long/);
  assert.throws(() => actionsCsv(Array(500).fill(action({
    title: "界".repeat(2000), description: "界".repeat(2000),
  }))), /4 MiB/);
});
