from django.contrib import admin

from .models import AddedEntry, ToolCall


@admin.register(ToolCall)
class ToolCallAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'user', 'app', 'tool', 'rows', 'outcome')
    list_filter = ('tool', 'outcome')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


@admin.register(AddedEntry)
class AddedEntryAdmin(ToolCallAdmin):
    list_display = ('created_at', 'user', 'app', 'kind', 'undone_at')       # (not what was bought, or for how much)
    list_filter = ('kind', 'app')
    exclude = ('details',)
