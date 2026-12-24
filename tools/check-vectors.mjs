// Checks protocol-vectors.json with Node alone. The app can copy these two functions.
import { createHash, createPublicKey, verify } from "node:crypto";
import { readFileSync } from "node:fs";

const publicKey = (raw) =>
  createPublicKey({ key: { kty: "OKP", crv: "Ed25519", x: raw }, format: "jwk" });

export function requestIsRight({ path, body, headers }, key) {
  const text = [
    "HW1-request", "POST", path,
    headers["Home-Watch-House"], headers["Home-Watch-Time"], headers["Home-Watch-Once"],
    createHash("sha256").update(body).digest("hex"),
  ].join("\n");
  return verify(null, Buffer.from(text), publicKey(key), Buffer.from(headers["Home-Watch-Signature"], "base64url"));
}

export function commandIsRight({ payload, signature }, key) {
  return verify(null, Buffer.from(`HW1-command\n${payload}`), publicKey(key), Buffer.from(signature, "base64url"));
}

const vectors = JSON.parse(readFileSync(new URL("../protocol-vectors.json", import.meta.url), "utf8"));
let wrong = 0;
const check = (name, good) => { if (!good) wrong += 1; console.log(good ? "ok   " : "WRONG", name); };

for (const request of vectors.requests) {
  check(request.path, requestIsRight(request, vectors.house_key.public));
  check(`${request.path}, body changed`, !requestIsRight({ ...request, body: `${request.body} ` }, vectors.house_key.public));
}
for (const { content, envelope } of vectors.commands) {
  check(content.kind, commandIsRight(envelope, vectors.app_key.public));
  check(`${content.kind}, content`, JSON.stringify(content) === Buffer.from(envelope.payload, "base64url").toString());
  check(`${content.kind}, other key`, !commandIsRight(envelope, vectors.house_key.public));
}
process.exit(wrong ? 1 : 0);
