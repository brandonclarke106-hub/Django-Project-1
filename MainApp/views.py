from django.shortcuts import render

from .models import Topic


def index(request):
    """The home page for Learning Log."""
    topics = Topic.objects.order_by('date_added')
    return render(request, 'MainApp/index.html', {'topics': topics})
