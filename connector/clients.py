"""How a client's published description (CIMD) is read."""
from oauth2_provider.cimd import SafeMetadataFetcher

SUPPORTED_GRANTS = ('authorization_code', 'refresh_token')


class MetadataFetcher(SafeMetadataFetcher):
    """Claude's and ChatGPT's descriptions ask for things we do not offer, which the library refuses outright.

    Both list a sign-in type we lack (jwt-bearer, for organisation-wide connect), so it is left out. ChatGPT says it
    would rather prove itself with a signed assertion (private_key_jwt) but that it can also connect as a public client,
    so it is taken as one. Asking the token address for anything we do not offer is still refused there.
    """

    def fetch(self, client_id):
        metadata, max_age = super().fetch(client_id)
        grants = metadata.get('grant_types') if isinstance(metadata, dict) else None
        if isinstance(grants, list) and 'authorization_code' in grants:
            metadata = {**metadata, 'grant_types': [g for g in grants if g in SUPPORTED_GRANTS]}
        methods = metadata.get('token_endpoint_auth_methods_supported') if isinstance(metadata, dict) else None
        if isinstance(methods, list) and 'none' in methods:
            metadata = {**metadata, 'token_endpoint_auth_method': 'none'}
        return metadata, max_age
