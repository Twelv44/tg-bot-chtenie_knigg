from django.contrib import admin
from django.urls import path, include

urlpatterns = [path('app/', include('diary.miniapp_urls')), path('admin/', admin.site.urls),
               path('', include('diary.panel_urls'))]
