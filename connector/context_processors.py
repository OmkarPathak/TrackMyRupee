from . import access


def connector_flags(request):
    user = getattr(request, 'user', None)
    return {'connected_apps_available': bool(user) and access.available_to(user)}
