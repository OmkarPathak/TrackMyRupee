"""How a client's published description (CIMD) is read."""
from oauth2_provider.cimd import SafeMetadataFetcher

SUPPORTED_GRANTS = ('authorization_code', 'refresh_token')


class MetadataFetcher(SafeMetadataFetcher):
    """Claude's description also lists a sign-in type we do not offer (jwt-bearer, for organisation-wide connect).

    The library refuses a description that lists more than one, so the ones we do not offer are left out. Asking the
    token address for one of them is still refused there.
    """

    def fetch(self, client_id):
        metadata, max_age = super().fetch(client_id)
        grants = metadata.get('grant_types') if isinstance(metadata, dict) else None
        if isinstance(grants, list) and 'authorization_code' in grants:
            metadata = {**metadata, 'grant_types': [g for g in grants if g in SUPPORTED_GRANTS]}
        return metadata, max_age
