from django.conf import settings
from django.db import models
from django.utils.text import slugify


class BlogPost(models.Model):
    title = models.CharField(max_length=200)
    slug = models.SlugField(max_length=200, unique=True, blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True)
    summary = models.TextField(help_text="A short summary of the blog post")
    content = models.TextField()
    published_date = models.DateTimeField(auto_now_add=True)
    updated_date = models.DateTimeField(auto_now=True)
    keywords = models.CharField(max_length=1000, blank=True, help_text="Comma-separated keywords for SEO")
    seo_title = models.CharField(max_length=70, blank=True, help_text="Title shown in search results (about 60 characters). Leave empty to use the post title.")
    seo_description = models.CharField(max_length=170, blank=True, help_text="Description shown in search results (about 155 characters). Leave empty to use the summary.")

    class Meta:
        ordering = ['-published_date']

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.title)
        super().save(*args, **kwargs)

    def __str__(self):
        return self.title

    @property
    def read_time(self):
        word_count = len(self.content.split())
        return max(1, word_count // 200)

    @property
    def meta_title(self):
        return self.seo_title or self.title

    @property
    def meta_description(self):
        return self.seo_description or self.summary
