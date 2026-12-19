const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

// shared/api.js là ES module và repo không có package.json; nạp qua data: URL để chạy được trên mọi bản Node.
const source = fs.readFileSync(path.join(__dirname, "../../web/shared/api.js"), "utf8");
const loadApi = () => import(`data:text/javascript;base64,${Buffer.from(source).toString("base64")}`);

test("retryAfterSeconds chỉ nhận số giây nguyên không âm", async () => {
  const { retryAfterSeconds } = await loadApi();
  assert.equal(retryAfterSeconds("10"), 10);
  assert.equal(retryAfterSeconds(" 30 "), 30);
  assert.equal(retryAfterSeconds("0"), 0);
  for (const bad of [null, undefined, "", "abc", "-5", "1.5", "Wed, 21 Oct 2026 07:28:00 GMT"]) {
    assert.equal(retryAfterSeconds(bad), 0, String(bad));
  }
});

test("gpuAutoRetryDelayMs chỉ tự thử lại khi Retry-After trong 1..30 giây", async () => {
  const { gpuAutoRetryDelayMs, GPU_AUTO_RETRY_MAX_S } = await loadApi();
  assert.equal(GPU_AUTO_RETRY_MAX_S, 30);
  assert.equal(gpuAutoRetryDelayMs(10), 10000);
  assert.equal(gpuAutoRetryDelayMs(1), 1000);
  assert.equal(gpuAutoRetryDelayMs(30), 30000);
  for (const bad of [0, 31, 60, -1, NaN, null, undefined, 2.5]) {
    assert.equal(gpuAutoRetryDelayMs(bad), null, String(bad));
  }
});
