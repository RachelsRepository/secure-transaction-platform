"""Unit tests for tenant ownership helpers."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from stip.presentation.auth import ALL_SCOPES, AuthPrincipal
from stip.presentation.tenancy import require_wallet_owned, require_wallets_same_tenant


def _principal(*, tenant_id=None, isolation: bool = True) -> AuthPrincipal:
    tid = tenant_id or uuid4()
    return AuthPrincipal(
        subject="test",
        actor_id=tid,
        tenant_id=tid,
        scopes=frozenset(ALL_SCOPES),
        tenant_isolation_enabled=isolation,
    )


@pytest.mark.asyncio
async def test_require_wallet_owned_noop_when_isolation_disabled() -> None:
    await require_wallet_owned(SimpleNamespace(), _principal(isolation=False), uuid4())


@pytest.mark.asyncio
async def test_require_wallet_owned_rejects_foreign_owner(monkeypatch: pytest.MonkeyPatch) -> None:
    tenant = uuid4()
    foreign = uuid4()
    wallet_id = uuid4()

    class FakeRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def get_by_id(self, wid):  # type: ignore[no-untyped-def]
            assert wid == wallet_id
            return SimpleNamespace(id=wid, owner_id=foreign)

        async def get_by_id_for_update(self, wid):  # type: ignore[no-untyped-def]
            return await self.get_by_id(wid)

    monkeypatch.setattr(
        "stip.presentation.tenancy.SqlAlchemyWalletRepository",
        FakeRepo,
    )
    with pytest.raises(HTTPException) as exc:
        await require_wallet_owned(SimpleNamespace(), _principal(tenant_id=tenant), wallet_id)
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_require_wallets_same_tenant_forbids_cross_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = uuid4()
    other = uuid4()
    w1, w2 = uuid4(), uuid4()

    class FakeRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def get_by_id(self, wid):  # type: ignore[no-untyped-def]
            owner = tenant if wid == w1 else other
            return SimpleNamespace(id=wid, owner_id=owner)

    monkeypatch.setattr(
        "stip.presentation.tenancy.SqlAlchemyWalletRepository",
        FakeRepo,
    )
    with pytest.raises(HTTPException) as exc:
        await require_wallets_same_tenant(
            SimpleNamespace(),
            _principal(tenant_id=tenant),
            w1,
            w2,
        )
    # Foreign wallet is treated as not found (non-disclosure) before cross-tenant 403.
    assert exc.value.status_code == 404


@pytest.mark.asyncio
async def test_require_wallets_same_tenant_allows_same_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant = uuid4()
    w1, w2 = uuid4(), uuid4()

    class FakeRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def get_by_id(self, wid):  # type: ignore[no-untyped-def]
            return SimpleNamespace(id=wid, owner_id=tenant)

    monkeypatch.setattr(
        "stip.presentation.tenancy.SqlAlchemyWalletRepository",
        FakeRepo,
    )
    await require_wallets_same_tenant(
        SimpleNamespace(),
        _principal(tenant_id=tenant),
        w1,
        w2,
    )


@pytest.mark.asyncio
async def test_require_hold_and_transaction_owned(monkeypatch: pytest.MonkeyPatch) -> None:
    from stip.presentation.tenancy import require_hold_owned, require_transaction_owned

    tenant = uuid4()
    wallet_id = uuid4()

    class FakeWalletRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def get_by_id(self, wid):  # type: ignore[no-untyped-def]
            return SimpleNamespace(id=wid, owner_id=tenant)

        async def get_by_id_for_update(self, wid):  # type: ignore[no-untyped-def]
            return await self.get_by_id(wid)

    class FakeHoldRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def get_by_id(self, hid):  # type: ignore[no-untyped-def]
            return SimpleNamespace(id=hid, wallet_id=wallet_id)

    class FakeLedgerRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def get_by_id(self, tid):  # type: ignore[no-untyped-def]
            return SimpleNamespace(id=tid, wallet_id=wallet_id)

    monkeypatch.setattr(
        "stip.presentation.tenancy.SqlAlchemyWalletRepository",
        FakeWalletRepo,
    )
    monkeypatch.setattr(
        "stip.presentation.tenancy.SqlAlchemyHoldRepository",
        FakeHoldRepo,
    )
    monkeypatch.setattr(
        "stip.presentation.tenancy.SqlAlchemyLedgerRepository",
        FakeLedgerRepo,
    )
    principal = _principal(tenant_id=tenant)
    await require_hold_owned(SimpleNamespace(), principal, uuid4())
    await require_transaction_owned(SimpleNamespace(), principal, uuid4())


@pytest.mark.asyncio
async def test_require_payment_intent_owned(monkeypatch: pytest.MonkeyPatch) -> None:
    from stip.presentation.tenancy import require_payment_intent_owned

    tenant = uuid4()
    wallet_id = uuid4()

    class FakeWalletRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def get_by_id(self, wid):  # type: ignore[no-untyped-def]
            return SimpleNamespace(id=wid, owner_id=tenant)

        async def get_by_id_for_update(self, wid):  # type: ignore[no-untyped-def]
            return await self.get_by_id(wid)

    class FakeIntentRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def get_by_id(self, iid):  # type: ignore[no-untyped-def]
            return SimpleNamespace(id=iid, wallet_id=wallet_id)

    monkeypatch.setattr(
        "stip.presentation.tenancy.SqlAlchemyWalletRepository",
        FakeWalletRepo,
    )
    monkeypatch.setattr(
        "stip.presentation.tenancy.SqlAlchemyPaymentIntentRepository",
        FakeIntentRepo,
    )
    await require_payment_intent_owned(
        SimpleNamespace(),
        _principal(tenant_id=tenant),
        uuid4(),
    )


@pytest.mark.asyncio
async def test_missing_hold_is_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    from stip.presentation.tenancy import require_hold_owned

    class FakeHoldRepo:
        def __init__(self, _session: object) -> None:
            pass

        async def get_by_id(self, hid):  # type: ignore[no-untyped-def]
            return None

    monkeypatch.setattr(
        "stip.presentation.tenancy.SqlAlchemyHoldRepository",
        FakeHoldRepo,
    )
    with pytest.raises(HTTPException) as exc:
        await require_hold_owned(SimpleNamespace(), _principal(), uuid4())
    assert exc.value.status_code == 404
