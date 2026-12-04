from django.urls import path
from . import miniapp_views as views
from . import miniapp_downloads as downloads

urlpatterns = [
    path('download/', downloads.download_file, name='miniapp_download'),
    path('api/books/<int:pk>/download/', downloads.issue_download),
    path('health/', views.health),
    path('', views.miniapp, name='miniapp'),
    path('api/books/', views.books),
    path('api/books/<int:pk>/content/', views.content),
    path('api/books/<int:pk>/status/', views.book_status),
    path('api/books/<int:pk>/rating/', views.book_rating),
    path('api/books/<int:pk>/library/', views.add_to_library),
    path('api/books/<int:pk>/progress/', views.progress),
    path('api/books/<int:pk>/forecast/', views.book_forecast),
    path('api/profile/', views.profile),
    path('api/books/<int:pk>/', views.book_detail),
    path('api/books/<int:pk>/position/', views.position),
    path('api/notes/', views.notes),
    path('api/notes/<int:pk>/', views.note_detail),
]
