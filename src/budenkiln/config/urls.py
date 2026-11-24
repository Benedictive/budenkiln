from budenkiln.web.views import live, ready
from django.contrib import admin
from django.urls import include, path
from django.shortcuts import redirect

urlpatterns = [
    path("health/live", live),
    path("health/ready", ready),
    path('budenkiln/', include('budenkiln.web.urls')),
    path('', lambda req: redirect('/budenkiln/')),
    path('admin/', admin.site.urls),
]
