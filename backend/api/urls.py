from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import lab_ai
from .views import (
    CategoriePlatViewSet, SousCategoriePlatViewSet,
    FournisseurViewSet, UniteViewSet, IngredientViewSet,
    ArticleFournisseurViewSet, PrixArticleViewSet, SynchroCatalogueViewSet,
    RecetteViewSet, PlatViewSet, StockPlatViewSet,
    TableRestaurantViewSet, CompteClientViewSet, EmployeViewSet,
    CanalCommandeViewSet, StatutCommandeViewSet, StatutPaiementViewSet,
    CommandeViewSet, PaiementViewSet, PlageTravailViewSet, MouvementStockViewSet,
    EcritureCaisseViewSet,
)
from .views_stripe import ConfigurationStripeView, CreerSessionCheckoutView, WebhookStripeView
from .views_email import ConfigurationEmailView, TestEmailView
from .views_users import (
    UtilisateursView, UtilisateurRolesView, UtilisateurInvitationView, UtilisateurEtatView,
)
from .views_integrations import (
    ConfigurationAgentEvenementsView, ConfigurationMeteoView,
    PromptsMistralView,
)
from .views_analyse import (
    EvenementViewSet, DonneeMeteoHoraireViewSet, IndicateurMeteoConfigViewSet,
    VenteAgregeeViewSet,
)

router = DefaultRouter()
router.register('categories-plat', CategoriePlatViewSet)
router.register('sous-categories-plat', SousCategoriePlatViewSet)
router.register('fournisseurs', FournisseurViewSet)
router.register('unites', UniteViewSet)
router.register('ingredients', IngredientViewSet)
router.register('articles-fournisseur', ArticleFournisseurViewSet)
router.register('prix-article', PrixArticleViewSet)
router.register('synchros-catalogue', SynchroCatalogueViewSet)
router.register('recettes', RecetteViewSet)
router.register('plats', PlatViewSet)
router.register('stocks-plat', StockPlatViewSet)
router.register('tables', TableRestaurantViewSet)
router.register('comptes-clients', CompteClientViewSet)
router.register('employes', EmployeViewSet)
router.register('canaux-commande', CanalCommandeViewSet)
router.register('statuts-commande', StatutCommandeViewSet)
router.register('statuts-paiement', StatutPaiementViewSet)
router.register('commandes', CommandeViewSet)
router.register('paiements', PaiementViewSet)
router.register('plages-travail', PlageTravailViewSet)
router.register('mouvements-stock', MouvementStockViewSet)
router.register('analyse/evenements', EvenementViewSet)
router.register('analyse/meteo-horaire', DonneeMeteoHoraireViewSet)
router.register('analyse/indicateurs-meteo', IndicateurMeteoConfigViewSet)
router.register('analyse/ventes', VenteAgregeeViewSet)
router.register('caisse/ecritures', EcritureCaisseViewSet)

urlpatterns = [
    path('', include(router.urls)),
    # État de l'IA du lab pour l'utilisateur (bandeau des écrans d'IA) — modal-ia I3 v7
    path('ai-status/', lab_ai.status_view),
    path('stripe/configuration/', ConfigurationStripeView.as_view(), name='stripe-configuration'),
    path('stripe/checkout/', CreerSessionCheckoutView.as_view(), name='stripe-checkout'),
    path('stripe/webhook/', WebhookStripeView.as_view(), name='stripe-webhook'),
    path('email/configuration/', ConfigurationEmailView.as_view(), name='email-configuration'),
    path('email/test/', TestEmailView.as_view(), name='email-test'),
    path('utilisateurs/', UtilisateursView.as_view(), name='utilisateurs'),
    path('utilisateurs/<str:user_id>/roles/', UtilisateurRolesView.as_view(), name='utilisateur-roles'),
    path('utilisateurs/<str:user_id>/inviter/', UtilisateurInvitationView.as_view(), name='utilisateur-inviter'),
    path('utilisateurs/<str:user_id>/etat/', UtilisateurEtatView.as_view(), name='utilisateur-etat'),
    # `mistral/configuration/` (saisie de la clé Mistral) retirée : l'IA est celle du lab
    # (Modal, par oauth-hub), aucune clé n'est saisie ici (chantier « modal-ia », I4, D6).
    path('mistral/prompts/', PromptsMistralView.as_view(), name='mistral-prompts'),
    path('agent-evenements/configuration/', ConfigurationAgentEvenementsView.as_view(), name='agent-evenements-configuration'),
    path('meteo/configuration/', ConfigurationMeteoView.as_view(), name='meteo-configuration'),
]
