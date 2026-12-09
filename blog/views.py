from django.http import Http404
from django.shortcuts import redirect
from django.views.generic import DetailView, ListView

from .models import BlogPost


class BlogListView(ListView):
    model = BlogPost
    template_name = 'blog/blog_list.html'
    context_object_name = 'posts'
    ordering = ['-published_date']

class BlogDetailView(DetailView):
    model = BlogPost
    template_name = 'blog/blog_detail.html'
    context_object_name = 'post'

    def get(self, request, *args, **kwargs):
        try:
            return super().get(request, *args, **kwargs)
        except Http404:
            # A variant of a post's address (a cut-off or different wording of the slug) goes to the post itself, once,
            # so search engines see one address per post. Only when exactly one post fits.
            asked = kwargs.get('slug', '')
            matches = [slug for slug in BlogPost.objects.values_list('slug', flat=True)
                       if len(asked) >= 20 and (slug.startswith(asked) or asked.startswith(slug))]
            if len(matches) == 1:
                return redirect('blog_detail', slug=matches[0], permanent=True)
            raise
