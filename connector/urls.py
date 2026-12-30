"""Included at the site root (the .well-known addresses must sit there)."""
from django.urls import path

from . import protocol, views

urlpatterns = [
    path('mcp', protocol.endpoint, name='mcp'),
    path('.well-known/oauth-protected-resource', views.resource_metadata),
    path('.well-known/oauth-protected-resource/mcp', views.resource_metadata, name='oauth-resource-metadata'),
    path('.well-known/oauth-authorization-server', views.server_metadata, name='oauth-server-metadata'),
    path('oauth/authorize/', views.authorize, name='oauth-authorize'),
    path('oauth/token/', views.token, name='oauth-token'),
    path('oauth/revoke/', views.revoke, name='oauth-revoke'),
    path('settings/connected-apps/', views.connected_apps, name='connected-apps'),
    path('settings/connected-apps/<int:pk>/disconnect/', views.disconnect_app, name='disconnect-app'),
    path('settings/connected-apps/added/<int:pk>/undo/', views.undo_added, name='undo-added'),
]
