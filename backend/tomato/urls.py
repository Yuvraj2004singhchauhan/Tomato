from django.urls import path

from .views_auth import LoginView, MeView, RegisterView
from .views_eval import EvalActorsView, EvalPayView
from .views_orders import OrderDetailView, OrdersView, OrderStatusView, OrderTrackView, RestaurantsView
from .views_payments import PaymentWebhookView
from .views_riders import OfferAcceptView, RiderLocationView, RiderMeView, RiderOffersView
from .views_support import HealthView, OpsDelayOrderView, OpsDelayReasonsView, SupportAskView

urlpatterns = [
    path("health", HealthView.as_view(), name="health"),
    # Auth
    path("auth/register", RegisterView.as_view(), name="auth-register"),
    path("auth/login", LoginView.as_view(), name="auth-login"),
    path("auth/me", MeView.as_view(), name="auth-me"),
    # Catalog and orders
    path("restaurants", RestaurantsView.as_view(), name="restaurants"),
    path("orders", OrdersView.as_view(), name="orders"),
    path("orders/<uuid:order_id>", OrderDetailView.as_view(), name="order-detail"),
    path("orders/<uuid:order_id>/status", OrderStatusView.as_view(), name="order-status"),
    path("orders/<uuid:order_id>/track", OrderTrackView.as_view(), name="order-track"),
    # Riders
    path("riders/me", RiderMeView.as_view(), name="rider-me"),
    path("riders/<uuid:rider_id>/location", RiderLocationView.as_view(), name="rider-location"),
    path("riders/<uuid:rider_id>/offers", RiderOffersView.as_view(), name="rider-offers"),
    path("riders/<uuid:rider_id>/offers/<uuid:offer_id>/accept", OfferAcceptView.as_view(), name="offer-accept"),
    # Payments
    path("payments/webhook", PaymentWebhookView.as_view(), name="payment-webhook"),
    # Support and ops
    path("support/ask", SupportAskView.as_view(), name="support-ask"),
    path("ops/delay-reasons", OpsDelayReasonsView.as_view(), name="ops-delay-reasons"),
    path("ops/delays", OpsDelayReasonsView.as_view(), name="ops-delays"),
    path("ops/delays/<uuid:order_id>", OpsDelayOrderView.as_view(), name="ops-delay-order"),
    path("ops/classify-delays", OpsDelayReasonsView.as_view(), name="ops-classify-delays"),
    path("admin/delay-reasons", OpsDelayReasonsView.as_view(), name="admin-delay-reasons"),
    # Eval hooks
    path("eval/actors", EvalActorsView.as_view(), name="eval-actors"),
    path("eval/pay", EvalPayView.as_view(), name="eval-pay"),
]
