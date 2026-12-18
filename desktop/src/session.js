const crypto = require("node:crypto");

const SESSION_COOKIE = "cardlister_session";

function newSessionToken() {
  return crypto.randomBytes(32).toString("base64url");
}

function sessionCookie(appUrl, token) {
  return { url: appUrl, name: SESSION_COOKIE, value: token, httpOnly: true, secure: false, sameSite: "strict" };
}

async function installSessionCookie(cookies, appUrl, token) {
  await cookies.set(sessionCookie(appUrl, token));
}

module.exports = { SESSION_COOKIE, newSessionToken, sessionCookie, installSessionCookie };
