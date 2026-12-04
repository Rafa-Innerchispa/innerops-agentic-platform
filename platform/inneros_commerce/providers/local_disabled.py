from __future__ import annotations

from inneros_commerce.models import PaymentProvider


class DisabledLocalProviders:
    """DATAWEB / Payphone interfaces — disabled until vendor docs + affiliation."""

    PROVIDERS = (PaymentProvider.DATAFAST, PaymentProvider.PAYPHONE)

    def status(self, provider: PaymentProvider) -> dict[str, str]:
        if provider not in self.PROVIDERS:
            return {"status": "unsupported"}
        return {
            "status": "disabled",
            "reason": "pending_vendor_documentation_and_affiliation",
            "simulated": "false",
        }

    def create_checkout(self, provider: PaymentProvider, **_kwargs) -> dict[str, str]:
        raise NotImplementedError(f"{provider.value}_not_enabled")