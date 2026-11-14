from azure.containerapps.sandbox import (
    EgressHeader,
    EgressHeaderValueRef,
    EgressPolicy,
    EgressRule,
    EgressRuleAction,
    EgressRuleMatch,
    EgressSecretRef,
)

ANTHROPIC_HOST = "api.anthropic.com"
# Sandbox group secrets the egress proxy reads, and the key holding each value.
# make sandbox-secrets copies them from Key Vault.
MODEL_KEY_SECRET = "model-key"
MODEL_KEY_SECRET_KEY = "API_KEY"
SANDBOX_AUTH_SECRET = "sandbox-auth"
SANDBOX_AUTH_SECRET_KEY = "VALUE"
SANDBOX_AUTH_HEADER = "X-Sandbox-Auth"


def build_egress_policy(api_host: str) -> EgressPolicy:
    """Build the egress policy of a turn sandbox.

    Everything is denied except two destinations, and the proxy adds each one's
    credential from a sandbox group secret, so no secret is ever inside the
    sandbox:

    - ``api.anthropic.com``, ``POST /v1/messages`` (and its sub-paths, such as
      ``count_tokens``): ``x-api-key`` from ``model-key``.
    - The API's ``/internal/`` routes, ``GET`` and ``POST``: ``X-Sandbox-Auth``
      from ``sandbox-auth``.

    The workspace blob mount is platform-level and doesn't go through the proxy.
    Traffic inspection is ``Full``: the proxy terminates TLS, so clients in the
    sandbox must trust its CA (the image points them at the system store).

    Args:
        api_host: Host name of the API's ``/internal`` routes, without scheme or
            port, e.g. ``ca-agents-api-h-cus.<env>.centralus.azurecontainerapps.io``.

    Returns:
        The policy to pass to ``begin_create_sandbox``.
    """
    return EgressPolicy(
        default_action="Deny",
        traffic_inspection="Full",
        rules=[
            _inject(
                "anthropic-with-injected-key",
                host=ANTHROPIC_HOST,
                path="/v1/messages*",
                methods=["POST"],
                header="x-api-key",
                secret=MODEL_KEY_SECRET,
                key=MODEL_KEY_SECRET_KEY,
            ),
            _inject(
                "platform-internal",
                host=api_host,
                path="/internal/*",
                methods=["GET", "POST"],
                header=SANDBOX_AUTH_HEADER,
                secret=SANDBOX_AUTH_SECRET,
                key=SANDBOX_AUTH_SECRET_KEY,
            ),
        ],
    )


def _inject(
    name: str,
    *,
    host: str,
    path: str,
    methods: list[str],
    header: str,
    secret: str,
    key: str,
) -> EgressRule:
    return EgressRule(
        name=name,
        match=EgressRuleMatch(host=host, path=path, methods=methods),
        action=EgressRuleAction(
            type="Transform",
            headers=[
                EgressHeader(
                    operation="Set",
                    name=header,
                    value_ref=EgressHeaderValueRef(
                        secret_ref=EgressSecretRef(secret_id=secret, secret_key=key)
                    ),
                )
            ],
        ),
    )
