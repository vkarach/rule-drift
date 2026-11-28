// The same project in JavaScript: different rules, each written once.

const canPublish = (post) => post.title && post.body && !post.draft;

const canComment = (user, post) => user.verified && !post.locked;

function isExpired(token, now) {
  return token.expiresAt < now || token.revoked;
}

module.exports = { canPublish, canComment, isExpired };
