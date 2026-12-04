from django.db import models


class Author(models.Model):
    name = models.CharField(max_length=255)
    bio = models.TextField(blank=True)


class Tag(models.Model):
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True)


class Book(models.Model):
    title = models.CharField(max_length=255)
    summary = models.TextField(blank=True)
    published = models.DateField(null=True)
    author = models.ForeignKey(Author, on_delete=models.CASCADE, related_name="books")
    tags = models.ManyToManyField(Tag, blank=True, related_name="books")
