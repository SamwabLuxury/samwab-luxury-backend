from django.urls import path

from apps.shop.listings.api.desk_views import DeskSummaryView, MyListingsView, MyVaultPiecesView
from apps.shop.listings.api.drop_views import DropListView, DropPageView
from apps.shop.listings.api.saved_views import SavedListingView, SavedListView
from apps.shop.listings.api.views import ListingDetailView, ListingListView, ShopFacetsView

app_name = "listings"

urlpatterns = [
    path("listings/", ListingListView.as_view(), name="list"),
    path("listings/facets/", ShopFacetsView.as_view(), name="facets"),
    path("listings/<uuid:id>/", ListingDetailView.as_view(), name="detail"),
    path("drops/", DropListView.as_view(), name="drops"),
    path("drops/<int:number>/", DropPageView.as_view(), name="drop"),
    path("me/saved/", SavedListView.as_view(), name="saved-list"),
    path("sell/listings/", MyListingsView.as_view(), name="desk-listings"),
    path("sell/desk/", DeskSummaryView.as_view(), name="desk-summary"),
    # Build E76: her pieces kept in the vault and not for sale.
    path("sell/vault-pieces/", MyVaultPiecesView.as_view(), name="desk-vault-pieces"),
    path("me/saved/<uuid:listing_id>/", SavedListingView.as_view(), name="saved"),
]
