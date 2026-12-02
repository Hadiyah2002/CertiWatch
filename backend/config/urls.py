from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path('admin/', admin.site.urls),
    path('api/auth/', include('accounts.urls')),
    path('api/', include('certificates.urls')),
]

# Uploaded documents are deliberately NOT served at /media/. Logged-in users
# get them via /api/certificates/{id}/document and /api/renewals/{id}/document.
