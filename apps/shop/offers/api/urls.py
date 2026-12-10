from django.urls import path

from apps.shop.offers.api import views

app_name = "offers"

urlpatterns = [
    path("listings/<str:id>/offers/", views.MakeOfferView.as_view(), name="make"),
    path("listings/<str:id>/offer-settings/", views.OfferSettingsView.as_view(), name="settings"),
    path("conversations/", views.ConversationListView.as_view(), name="conversations"),
    path(
        "conversations/<str:id>/messages/",
        views.ConversationMessagesView.as_view(),
        name="messages",
    ),
    path("offers/<str:id>/accept/", views.AcceptOfferView.as_view(), name="accept"),
    path("offers/<str:id>/counter/", views.CounterOfferView.as_view(), name="counter"),
    path("offers/<str:id>/decline/", views.DeclineOfferView.as_view(), name="decline"),
    path("offers/<str:id>/withdraw/", views.WithdrawOfferView.as_view(), name="withdraw"),
]
