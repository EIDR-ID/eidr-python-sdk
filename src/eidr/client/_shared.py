"""Helpers shared between the sync and async client modules.

Functions in here have no I/O dependencies and are usable from
either :class:`~eidr.client.Client` or :class:`~eidr.client.AsyncClient`.
Kept in a separate module rather than imported from one client into
the other to avoid circular-import risk and to make the
"this is purely shared utility code" intent explicit.

If anything here grows runtime state (caches, registry lookups,
etc.), it should likely move back into a client module — the
contract here is "stateless free functions only."
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from urllib.parse import quote

from lxml import etree

from eidr.client._response import (
    ParsedResponse,
    _child_int,
    _child_text,
    extract_record_xml,
    parse_response,
)
from eidr.client._results import CredentialValidation
from eidr.codecs.xml import to_codec_dict
from eidr.errors import EIDRClientError, EIDRProtocolError, EIDRRegistryError, EIDRSDKPolicyError
from eidr.models._parse import ParsedRecord, parse_codec_dict
from eidr.models.user import UserRecord

if TYPE_CHECKING:
    from eidr.client._operations import ResolutionType
    from eidr.client._results import PendingAcknowledgement, SystemStatus
    from eidr.codecs._rules import CodecDict
    from eidr.credentials import Credentials
    from eidr.models._validation import SubmissionMode
    from eidr.models.content import ContentRecord
    from eidr.registries import Registry


def coerce_id_to_str(value: object, *, param_name: str) -> str:
    """Coerce an ID-like value to a non-empty string.

    Accepts plain strings and any value with a ``__str__`` (e.g.
    :class:`~eidr.models.ids.EIDRID` value objects, which is what
    ``ServiceRecord.id`` / ``PartyRecord.id`` / ``ContentRecord.id``
    return).

    Discovered as a smoke-script bug during M9 live-test pass round
    2: callers naturally chain ``client.delete_service(record.id)``
    after a ``create_service`` call, but ``record.id`` is an
    :class:`EIDRID`, not a string. The previous validation
    (``if not service_id or not service_id.strip()``) raised
    ``AttributeError: 'EIDRID' object has no attribute 'strip'``,
    breaking the natural usage pattern.

    Raises:
        ValueError: If the value is ``None``, empty after stripping,
            or otherwise unusable.
    """
    if value is None:
        raise ValueError(f"{param_name} must be non-empty")
    text = str(value).strip()
    if not text:
        raise ValueError(f"{param_name} must be non-empty")
    return text


#: Page size of a single-token status lookup. 25 is the size verified on
#: sandbox2 when the GET form was fixed (2026-07-14); a batch poll asks
#: for more (see :data:`eidr.client._batch._BATCH_PAGE_SIZE`).
STATUS_PAGE_SIZE = 25


def status_token_path(
    token: str, *, page_number: int = 1, page_size: int = STATUS_PAGE_SIZE
) -> str:
    """Return the ``GET`` path for one page of a token's status lookup.

    The one place the verified URL shape lives, so ``status_lookup`` (both
    clients) and the batch pager cannot drift apart. The registry rejects
    the bare ``/status/{token}`` form with code 3 and requires the
    ``token/`` segment plus ``pageNumber`` (REST API Reference v2.3
    §2.3.4; verified on sandbox2 2026-07-14). The token is interpolated
    once, here, so its encoding is applied in one place.

    The token is percent-encoded with nothing kept safe: a caller-chosen
    user token may hold ``/ ? # %``, which would otherwise change the path
    or start the query. The registry decodes the escapes (sandbox2 probe
    2026-12-03; FCR AR-03).
    """
    return f"/status/token/{quote(token, safe='')}?pageNumber={page_number}&pageSize={page_size}"


def resolve_resource_path(eidr_id: str) -> str:
    """Return the resolve-endpoint URL path for an EIDR ID.

    Uses the ID's prefix to distinguish Content / Party / Service:

    * ``10.5240/...`` → ``/object/{id}`` (Content)
    * ``10.5237/...`` → ``/party/resolve/{id}``
    * ``10.5239/...`` → ``/service/resolve/{id}``

    If the prefix is unrecognized we default to Content; the registry
    will return a not-found error for truly invalid IDs.

    Underscore-prefixed module but a plain (non-prefixed) function
    name: callers are sibling client modules, not the public API.
    The function is not exported from :mod:`eidr.client`.
    """
    stripped = eidr_id.strip()
    if stripped.startswith("10.5237/"):
        return f"/party/resolve/{stripped}"
    if stripped.startswith("10.5239/"):
        return f"/service/resolve/{stripped}"
    # Default to Content (10.5240/... and unrecognized prefixes).
    return f"/object/{stripped}"


def coerce_registry(
    registry: Registry | str | None,
    credentials: Credentials | None,
    *,
    custom_writable: bool = True,
    custom_description: str = "Custom endpoint",
) -> Registry:
    """Turn the ``registry`` constructor argument into a :class:`Registry`.

    Accepts a :class:`Registry`, a name for :func:`eidr.registries.by_name`
    (``"production"``, ``"sb2"``, …), a raw ``http(s)://`` URL, or
    ``None``. ``None`` falls back to ``credentials.base_url`` — the
    ``<url>`` of an ``eidr-config.xml``, the ``base_url`` of a secrets
    file, or ``EIDR_BASE_URL`` — which was loaded by every
    :class:`~eidr.credentials.Credentials` source but, before 1.2.0,
    never consumed. A URL that matches a named registry becomes that
    registry (so its read-only flag applies); any other URL becomes a
    ``CUSTOM`` registry, writable unless ``custom_writable=False``.

    The mirror clients pass ``custom_writable=False`` and their own
    ``custom_description``: the feed is read-only, and routing them
    through here means a fix to URL matching lands in one place
    rather than three.

    Raises:
        EIDRClientError: When ``registry`` is ``None`` and the
            credentials carry no ``base_url`` (or there are none).
        EIDRUnknownRegistryError: When a registry name is unknown (a
            subclass of both EIDRClientError and KeyError).
    """
    from eidr.registries import Registry as _Registry
    from eidr.registries import by_name, by_url

    if registry is None:
        base_url = credentials.base_url if credentials is not None else None
        if not base_url:
            raise EIDRClientError(
                "No registry given: pass registry= (a Registry, a name such as "
                "'production' or 'sandbox2', or a URL) or supply Credentials "
                "whose base_url is set (the <url> of an eidr-config.xml, the "
                "base_url of a secrets file, or EIDR_BASE_URL)."
            )
        registry = base_url
    if isinstance(registry, str):
        if registry.startswith(("http://", "https://")):
            return by_url(registry) or _Registry(
                name="CUSTOM",
                url=registry,
                writable=custom_writable,
                description=custom_description,
            )
        return by_name(registry)
    return registry


def _is_registry_status(exc: BaseException, code: int, type_str: str) -> bool:
    """``True`` when a registry exception carries the given status code or type."""
    exc_code = getattr(exc, "code", None)
    try:
        if exc_code is not None and int(exc_code) == code:
            return True
    except (TypeError, ValueError):
        pass
    return (getattr(exc, "type", None) or "").strip().lower() == type_str


#: ``EIDRSDKPolicyError.policy`` for the temporarily withdrawn DOI kernel view.
DOI_KERNEL_UNAVAILABLE_POLICY = "doi_kernel_unavailable"


def refuse_withdrawn_view(eidr_id: str, resolution_type: ResolutionType, *, operation: str) -> None:
    """Refuse a withdrawn view politely, before any network call.

    The DOI kernel view is withdrawn while the registry replaces its
    DOI resolution format (operator ruling, 2026-11-24). The view
    returns in the release that supports the new format. Restoring it
    means deleting the one call to this function in
    :func:`resolve_query_params`; the enum member, its shorthands, the
    Party / Service ``type=doi`` translation, and the offline
    :class:`~eidr.models.KernelMetadata` parser are all kept for that
    day. (The check lives here rather than inline so the translation
    stays reachable to the type checker meanwhile.)
    """
    from eidr.client._operations import ResolutionType

    if resolution_type is not ResolutionType.DOI_KERNEL:
        return
    raise EIDRSDKPolicyError(
        f"Sorry, the DOI kernel view is temporarily unavailable in this "
        f"version of the EIDR SDK, so {operation}() did not request it for "
        f"{eidr_id.strip()!r}. The EIDR registry is replacing its DOI "
        f"resolution format, and the view will return in an SDK release "
        f"that supports the new format. Every other view works as usual; "
        f"the Full view carries the same record data.",
        policy=DOI_KERNEL_UNAVAILABLE_POLICY,
        operation=operation,
    )


#: ``EIDRSDKPolicyError.policy`` for ``set_service_parent()``, which the
#: registry does not support.
SERVICE_REPARENT_UNSUPPORTED_POLICY = "service_reparent_unsupported"


def refuse_service_reparent(service_id: str, parent_id: str, *, operation: str) -> None:
    """Refuse ``set_service_parent()`` before any network call (operator, D25).

    The registry has no reparent-service operation: ``POST
    /service/parent/{id}?parent=`` answered ``Code 3 invalid request`` on
    sandbox2 on 2026-09-12. Until 1.4 the method still sent it and raised
    the registry's rejection; the operator ruled on 2026-12-04 that it
    refuses locally instead, an exception to the version policy recorded
    in ``STABILITY.md``.
    """
    raise EIDRSDKPolicyError(
        f"{operation}() is not supported: the EIDR registry has no "
        f"reparent-service operation, so no request was sent for "
        f"{service_id!r} -> {parent_id!r}. Set the Parent field of the "
        f"service record and call modify_service() instead.",
        policy=SERVICE_REPARENT_UNSUPPORTED_POLICY,
        operation=operation,
    )


def resolve_query_params(
    eidr_id: str,
    resolution_type: ResolutionType,
    *,
    follow_alias: bool,
    operation: str = "resolve",
) -> dict[str, str] | None:
    """Build the ``?type=…&followAlias=…`` parameters for a resolve GET.

    Content IDs use the :class:`ResolutionType` wire values verbatim
    (``Full`` is the registry default and is omitted). Party and
    Video Service IDs use the administrative vocabulary — ``full``
    (omitted, the default) or ``doi`` — so :attr:`ResolutionType.FULL`
    and :attr:`ResolutionType.DOI_KERNEL` are translated and every
    other view is refused before any network round-trip (the registry
    has no such view for those record kinds).

    Returns ``None`` when no parameter is needed, so callers can pass
    the result straight to the transport.

    :attr:`ResolutionType.DOI_KERNEL` is temporarily refused for every
    record kind (see :func:`refuse_withdrawn_view`).

    Raises:
        ValueError: A content-only view was requested for a Party or
            Service ID.
        EIDRSDKPolicyError: The DOI kernel view was requested (policy
            ``"doi_kernel_unavailable"``).
    """
    from eidr.client._operations import ResolutionType

    # Temporary (operator, 2026-11-24): delete this call to restore the view.
    refuse_withdrawn_view(eidr_id, resolution_type, operation=operation)

    stripped = eidr_id.strip()
    params: dict[str, str] = {}
    if stripped.startswith(("10.5237/", "10.5239/")):
        if resolution_type is ResolutionType.DOI_KERNEL:
            params["type"] = "doi"
        elif resolution_type is not ResolutionType.FULL:
            kind = "Party" if stripped.startswith("10.5237/") else "Service"
            raise ValueError(
                f"{kind} records support only the Full and DOIKernel views; "
                f"got resolution_type={resolution_type.value!r} for {stripped!r}."
            )
    elif resolution_type is not ResolutionType.FULL:
        params["type"] = resolution_type.value
    if not follow_alias:
        params["followAlias"] = "false"
    return params or None


def xml_to_record_codec_dict(xml_bytes: bytes) -> CodecDict:
    """Parse XML and strip the one-key root wrapper for record constructors.

    Used by Party/Service write-path response handling: the server
    returns a record body wrapped in its root element (``<Service>``
    or ``<Party>``), but the record wrapper's ``from_codec_dict``
    constructor expects the root's *body*, not the root itself. So
    we parse, find the single top-level key, and return its value.

    If the parsed result doesn't have the expected single-root
    shape (an unexpected envelope shape from the registry, for
    instance), we return the parsed result as-is and let the
    record wrapper raise its own error — the codec layer doesn't
    have enough context to give a better message.
    """
    from eidr.codecs import xml as xml_codec

    parsed = xml_codec.to_codec_dict(xml_bytes)
    if isinstance(parsed, dict) and len(parsed) == 1:
        only_value = next(iter(parsed.values()))
        if isinstance(only_value, dict):
            return only_value
    return parsed


def embed_party_password(party_xml: bytes | str, password: str) -> str:
    """Inject a ``<Password>`` element into a party body for create.

    The schema's ``partyCreationType`` requires ``<Password>`` as
    the last child of the party body. :meth:`PartyRecord.to_xml`
    produces a body suitable for resolution (no password); for
    create operations we splice in a ``<Password>`` element before
    serializing.

    The schema's ``simplePasswordType`` constrains valid characters
    at the registry side; we don't validate here. lxml handles
    XML-escaping for the password value.

    Idempotent against already-embedded passwords: if the input
    already has a ``<Password>`` child, it's replaced.
    """
    if isinstance(party_xml, str):
        party_xml = party_xml.encode("utf-8")
    root = etree.fromstring(party_xml)
    ns = etree.QName(root).namespace
    password_tag = f"{{{ns}}}Password" if ns else "Password"

    for existing in root.findall(password_tag):
        root.remove(existing)

    pwd_el = etree.SubElement(root, password_tag)
    pwd_el.text = password

    result = etree.tostring(root, encoding="unicode")
    assert isinstance(result, str)
    return result


# ── Party-write Superparty gate ─────────────────────────────────────────────


#: Default Superparty ID — the EIDR registry hard-codes a single Party as
#: the only one allowed to perform Party-administration operations
#: (create / modify / delete / alias / activate / deactivate /
#: change-password). This ID is a universal constant across all EIDR
#: registries (production, sandbox1, sandbox2, sandbox2-mirror) per the
#: maintainer; the SDK exposes it as a configurable :class:`~eidr.Client`
#: kwarg in case future rotation is needed.
DEFAULT_SUPERPARTY_ID = "10.5237/superparty"

#: Operation names — used in :class:`EIDRSDKPolicyError` messages and as
#: keys in unit tests. Mirrors the ``Client`` method names so that
#: ``policy_error.operation == "create_party"`` is greppable.
SUPERPARTY_GATED_OPERATIONS: frozenset[str] = frozenset(
    {
        "create_party",
        "modify_party",
        "delete_party",
        "alias_party",
        "activate_party",
        "deactivate_party",
        "change_party_password",
        # Administrative surface (2026-09-12); see the section comment in
        # _client.py for the four that are deliberately not gated.
        "list_users",
        "create_user",
        "modify_user",
        "reparent_user",
        "activate_user",
        "deactivate_user",
        "acl_add",
        "acl_remove",
        "acl_clear",
        "set_party_roles",
        "system_status",
        "system_sql",
        # System controls (2026-11-25): registry-wide switches,
        # Superparty-only per the Administrators Handbook.
        "system_reset",
        "system_mirror",
        "system_readonly",
        "force_token_status",
    }
)


def check_superparty_gate(
    *,
    enforce: bool,
    superparty_id: str,
    caller_party_id: str,
    operation: str,
) -> None:
    """Raise :class:`~eidr.errors.EIDRSDKPolicyError` if the gate refuses.

    The Party-write Superparty gate is the SDK's client-side
    enforcement of a registry-side policy: only the Party whose ID
    matches the registry's hard-coded "Superparty" is permitted to
    execute Party-administration operations. The registry rejects
    other callers server-side; the SDK refuses earlier with a
    clearer message.

    The gate is *strict by default* (``enforce=True``). Callers can
    disable it by setting ``enforce_superparty_gate=False`` on their
    :class:`Client` / :class:`AsyncClient`, but the resulting
    requests will still be rejected by the registry — disabling is
    only useful for testing the SDK itself or for the unusual case
    of a caller who is the Superparty under a different ID than
    the SDK's default.

    Args:
        enforce: If ``False``, this function is a no-op.
        superparty_id: The Party ID the gate requires the caller to
            match (typically :data:`DEFAULT_SUPERPARTY_ID`).
        caller_party_id: The Party ID configured on the SDK client
            (from ``creds.party_id``).
        operation: The SDK method name being invoked
            (e.g., ``"create_party"``). Surfaced in the error
            message and as the ``operation`` attribute of the
            raised exception.

    Raises:
        EIDRSDKPolicyError: If ``enforce`` is true and
            ``caller_party_id != superparty_id``. The exception
            carries ``policy="superparty_required"`` plus the
            configured / required values for callers that want to
            inspect them programmatically.
    """
    if not enforce:
        return
    if caller_party_id == superparty_id:
        return
    raise EIDRSDKPolicyError(
        f"{operation}() requires Superparty credentials. "
        f"The configured Party ID ({caller_party_id!r}) does not "
        f"match the configured Superparty ID ({superparty_id!r}). "
        f"Party-administration operations are restricted by the "
        f"EIDR registry to a single hard-coded Party; general-"
        f"purpose callers should not invoke them. To override "
        f"the gate (e.g., for testing the SDK itself), pass "
        f"enforce_superparty_gate=False to the Client constructor.",
        policy="superparty_required",
        operation=operation,
        configured_value=caller_party_id,
        required_value=superparty_id,
    )


# ─── system controls (shared by Client and AsyncClient) ─────────────────


def system_control_path(endpoint: str, on: bool) -> str:
    """``/system/{endpoint}/on`` or ``/system/{endpoint}/off``."""
    return f"/system/{endpoint}/{'on' if on else 'off'}"


def confirm_system_state(
    status: SystemStatus,
    *,
    operation: str,
    read_only: bool | None = None,
    mirroring: bool | None = None,
) -> SystemStatus:
    """Raise unless the registry's answer shows the state just requested.

    Every system control answers with the registry's
    ``<SystemStatus>`` after the change, so the SDK checks it rather
    than reporting success on the HTTP status alone. A registry that
    put itself into read-only mode after a problem may stay there when
    asked to leave it; that answer raises here, and
    :meth:`~eidr.client.Client.system_reset` is the remedy.

    Raises:
        EIDRRegistryError: The answer does not show the requested state.
    """
    problems: list[str] = []
    if read_only is not None and status.is_read_only != read_only:
        problems.append(
            f"read-only mode is {'on' if status.is_read_only else 'off'} "
            f"(Action code {status.action_code}, {status.action!r})"
        )
    if mirroring is not None and status.is_mirroring != mirroring:
        problems.append(f"mirroring is {'on' if status.is_mirroring else 'off'}")
    if problems:
        raw = status.raw_response.raw_body if status.raw_response is not None else None
        raise EIDRRegistryError(
            f"{operation}: the registry answered, but its status says "
            + " and ".join(problems)
            + ". The change did not take effect.",
            response=raw,
        )
    return status


def pending_request_xml(token: object, status: str) -> tuple[str, str, str]:
    """Validate a forced-status request and build its ``<Message>`` body.

    Returns:
        ``(token, status, xml)`` with the token stripped and the status
        lower-cased.

    Raises:
        ValueError: The token is not a registry token (digits only) or
            the status is not one the registry accepts.
    """
    from eidr.client._results import FORCEABLE_TOKEN_STATUSES

    raw = getattr(token, "value", token)
    text = coerce_id_to_str(raw, param_name="token")
    if not text.isdigit():
        raise ValueError(f"token must be a registry token (digits only), got {text!r}")
    wanted = str(status).strip().lower()
    if wanted not in FORCEABLE_TOKEN_STATUSES:
        allowed = ", ".join(sorted(FORCEABLE_TOKEN_STATUSES))
        raise ValueError(
            f"status {status!r} is not one the registry is known to accept; allowed: {allowed}"
        )
    xml = (
        '<Message xmlns="http://www.eidr.org/schema">'
        f"<Token>{text}</Token><Status>{wanted}</Status></Message>"
    )
    return text, wanted, xml


def pending_acknowledgement_from(body: str, *, token: str, status: str) -> PendingAcknowledgement:
    """Read the answer to ``PUT /admin/pending``; raise unless it is ``success``.

    Raises:
        EIDRProtocolError: And subclasses, for a status envelope
            reporting a failure (a ``Code 5`` for a non-Superparty
            caller, for instance), and for a body of any other shape.
        EIDRRegistryError: ``<Acknowledgement>`` is not ``success``.
    """
    from eidr.client._response import raise_for_status
    from eidr.client._results import PendingAcknowledgement

    operation = f"force_token_status {token}"
    raise_for_status(body, operation=operation)
    root = etree.fromstring(body.encode("utf-8"))
    ack_el = root.find("{http://www.eidr.org/schema}Acknowledgement")
    if etree.QName(root).localname != "Message" or ack_el is None:
        raise EIDRProtocolError(
            f"{operation}: expected <Message><Acknowledgement>, got: {body[:200]!r}",
            response=body,
        )
    ack = (ack_el.text or "").strip()
    if ack.lower() != "success":
        raise EIDRRegistryError(
            f"{operation}: the registry answered {ack!r}. It says this for a "
            f"token it does not know and for one that has already finished.",
            type=ack,
            response=body,
        )
    return PendingAcknowledgement(token=token, status=status, acknowledgement=ack, raw_body=body)


# ─── moved from _client so both clients import them from here (FCR AA-02) ───


def build_altid_query(
    value: str,
    *,
    alt_type: str | None = None,
    domain: str | None = None,
    relation: str | None = None,
) -> str:
    """Build a query expression for alternate-ID lookup.

    The EIDR registry does not expose a native AltID resolve
    endpoint; AltID resolution is implemented as a ``/query/``
    POST with an ``AlternateID`` filter expression. This helper
    constructs the canonical expression so callers don't have to
    know the internal mechanism.

    Match strings are quoted; double-quotes within the value are
    escaped by doubling (EIDR query grammar convention).
    """

    def _q(s: str) -> str:
        return '"' + s.replace('"', '""') + '"'

    clauses: list[str] = [f"/FullMetadata/BaseObjectData/AlternateID IS {_q(value)}"]
    if alt_type is not None:
        clauses.append(f"/FullMetadata/BaseObjectData/AlternateID/@type IS {_q(alt_type)}")
    if domain is not None:
        clauses.append(f"/FullMetadata/BaseObjectData/AlternateID/@domain IS {_q(domain)}")
    if relation is not None:
        clauses.append(f"/FullMetadata/BaseObjectData/AlternateID/@relation IS {_q(relation)}")
    return " AND ".join(clauses)


def apply_pre_submission_pipeline(
    record: ContentRecord,
    *,
    validate: bool,
    normalize: bool,
    strip_empty: bool,
    submission_mode: SubmissionMode,
) -> ContentRecord:
    """Apply optional pre-submission steps to a ContentRecord.

    Order is fixed: normalize → strip_empty → validate. Each step
    runs only if its flag is ``True``. The original record is not
    mutated; a new :class:`ContentRecord` is constructed from the
    transformed codec dict when any step runs.

    Args:
        record: Caller-supplied record.
        validate: When ``True``, run :meth:`ContentRecord.validate_strict`
            after any normalization/stripping. Raises
            :class:`~eidr.errors.EIDRValidationError` on any error.
        normalize: When ``True``, apply
            :func:`eidr.models.normalize_whitespace` to the record's
            codec dict.
        strip_empty: When ``True``, apply
            :func:`eidr.models.strip_empty_tags` to remove
            empty elements (which the registry rejects).
        submission_mode: Forwarded to ``validate_strict``.
            ``"create"`` enforces ID-must-be-absent, ``"modify"``
            enforces ID-must-be-present, ``None`` only validates ID
            format if present.

    Returns:
        The transformed record (or the original if no flags are set).
    """
    if not (validate or normalize or strip_empty):
        return record

    # Apply transforms only when needed; avoid building a new record
    # for the validate-only path.
    if normalize or strip_empty:
        from eidr.models import normalize_whitespace, strip_empty_tags
        from eidr.models.content import ContentRecord as _ContentRecord

        data = record.data
        if normalize:
            data = normalize_whitespace(data)
        if strip_empty:
            data = strip_empty_tags(data)
        record = _ContentRecord.from_codec_dict(data)

    if validate:
        record.validate_strict(mode=submission_mode)

    return record


def require_user_id(value: object) -> str:
    """Coerce and check a User ID, before any request."""
    text = coerce_id_to_str(value, param_name="user_id")
    if not text.startswith("10.5238/"):
        raise ValueError(f"Expected a 10.5238/ User ID, got {text!r}")
    return text


def user_record_from(parsed: ParsedResponse, user_id: str) -> UserRecord:
    """Turn a ``<User>`` response into a record, or say what came back instead."""
    if parsed.kind != "record":
        raise EIDRProtocolError(
            f"Expected a <User> record for {user_id}, got envelope "
            f"kind={parsed.kind!r} (status_code={parsed.status_code})."
        )
    return UserRecord.from_xml(extract_record_xml(parsed))


def id_list_from(parsed: ParsedResponse, child: str) -> list[str]:
    """Read a ``<UserIDList>`` / ``<PartyIDList>``, de-duplicated, in order.

    The registry can repeat an entry — adding a party already on an ACL
    appends a second one — and a caller counting the list would be
    misled by that.
    """
    ns = {"eidr": "http://www.eidr.org/schema"}
    seen: set[str] = set()
    out: list[str] = []
    for element in parsed.root.findall(f"eidr:{child}", ns):
        text = (element.text or "").strip()
        if text and text not in seen:
            seen.add(text)
            out.append(text)
    return out


#: The three answers ``/credentials/validate/`` gives, all on non-zero
#: status codes (REST API Reference; probed 2026-09-07).
CREDENTIAL_CODES: dict[int, bool] = {15: True, 16: False, 17: False}


def credential_validation_from(body: str, user_id: str) -> CredentialValidation:
    """Read a credential-validation answer without treating it as a fault.

    Codes 15/16/17 are answers. Anything else — an authentication
    failure, say — is a real error, so it goes through the ordinary
    dispatcher and raises.
    """
    try:
        root = etree.fromstring(body.encode("utf-8") if isinstance(body, str) else body)
    except etree.XMLSyntaxError:
        root = None
    if root is not None and etree.QName(root).localname == "AdminResponse":
        code = _child_int(root, "Code")
        if code is not None and code in CREDENTIAL_CODES:
            return CredentialValidation(
                valid=CREDENTIAL_CODES[code],
                code=code,
                type=_child_text(root, "Type") or "",
                details=_child_text(root, "Details") or None,
            )
    # Not one of the three answers: let the ordinary dispatcher raise.
    parse_response(body, operation=f"validate_credentials {user_id}")
    raise EIDRProtocolError(
        f"validate_credentials {user_id}: the registry answered with a success "
        f"envelope instead of one of codes 15/16/17."
    )


def record_from_parsed(parsed: ParsedResponse) -> ParsedRecord:
    """Turn a ``kind == "record"`` response into its typed record, parsing once.

    The record root of a ``"record"`` response is the document root
    (``parse_response`` builds that kind only from a resolve-style root),
    so the codec can walk the already-parsed element directly. Before
    FCR AP-01 the element was serialized back to bytes and parsed again;
    for a document root the two give identical codec dicts, measured
    across every parseable fixture with and without the bundled hints
    (``tests/test_record_from_parsed.py`` keeps that agreement pinned).
    This is not true for an element taken from inside a larger tree,
    which is why the query and graph paths still hand bytes to the models.
    """
    if parsed.kind != "record":
        raise ValueError(
            f"record_from_parsed() expects a record response; got kind={parsed.kind!r}"
        )
    return parse_codec_dict(to_codec_dict(parsed.root))
