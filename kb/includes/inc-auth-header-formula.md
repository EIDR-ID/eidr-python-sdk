<!-- INCLUDE FRAGMENT: inc-auth-header-formula
     Single source of truth for the EIDR authorization header.
     Included by: credentials-and-auth, registering-content,
     party-and-service-writes, mirror-transaction-feed. -->

EIDR uses a proprietary `Eidr` HTTP Authorization scheme that carries
the User ID, Party ID, and a hashed password in one header:

```
Authorization: Eidr <UserID>:<PartyID>:<PasswordShadow>
```

The password is never sent in the clear. The **password shadow** is:

```
PasswordShadow = Base64(SHA-256(password))
```

The SHA-256 hash is taken over the UTF-8 bytes of the password, and
the Base64 encoding is of the raw 32-byte binary digest (not of its
hexadecimal text), padded to a multiple of four characters. The
result is a 44-character string ending in `=`.

The SDK computes this for you — you supply the plaintext password to
`Credentials`, and the SDK builds the header. You only need the
formula if you are debugging a header by hand or implementing auth
outside the SDK. For that, `eidr.auth.make_auth_header(user_id,
party_id, password)` returns the complete header value, and
`eidr.auth.password_shadow(password)` returns just the shadow.

**Verification vector.** To confirm a password-hashing implementation,
hash the exact string `SHA-256 Test`. The correct shadow is:

```
wh/zBzmZSafRJlfgkVtSR3Z4jutQemvrwA+riwZB99c=
```

The scheme token `Eidr` is case-insensitive; the rest of the header
value is case-sensitive.
