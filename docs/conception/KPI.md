# Indicateurs métier (scénario A : e-commerce)

Valeurs calculées sur `data/ecommerce_logs.json` (10 000 logs, du 30 novembre au 29 décembre 2026). Elles changent dans l'application dès que de nouveaux logs arrivent.

Une action est « réussie » quand son code HTTP est inférieur à 400.

## KPI demandés par l'énoncé

| KPI | Calcul | Valeur | Où le voir |
|---|---|---|---|
| Taux de conversion | paiements réussis / fiches produit vues | 337 / 2 146 = **15,7 %** | Analytics |
| Abandon de panier | 1 − commandes créées / ajouts au panier | 1 − 438 / 869 = **49,6 %** | Analytics |
| Temps moyen de traitement des commandes | moyenne de `response_time_ms` des logs `order_created` | **283 ms** | Dashboard > Customize > Response Time by Service (order-service) |
| Erreurs par service | logs avec un code ≥ 400, par service | catalog-service : 483, auth-service : 145, cart-service : 97 | Analytics |
| Pics de trafic | volume par heure comparé au rythme habituel | pic : **38 logs** en une heure | Analytics, Machine Learning |

## KPI complémentaires

| KPI | Calcul | Valeur | Où le voir |
|---|---|---|---|
| Transactions réussies | paiements réussis | **337** | Analytics |
| Revenus | somme de `amount` des paiements réussis, hors EUR | **180 022** | Analytics |
| Taux d'erreur | logs avec un code ≥ 400 / tous les logs | **8,5 %** | Analytics |
| Temps de réponse moyen | moyenne de `response_time_ms` | **125 ms** | Dashboard, Analytics |
| Erreurs prévues demain | régression de Poisson sur 30 jours | selon les logs | Machine Learning |

## Limites
- Les taux comparent des **nombres d'événements**, pas des parcours suivis client par client : un client qui regarde dix produits compte dix fois.
- Le temps de traitement est le temps de réponse de l'API à la création de la commande, pas la durée jusqu'à la livraison.
- Le « taux d'erreur » compte aussi les erreurs du client (4xx). La carte « Error & Critical Logs » du Dashboard compte les logs de niveau ERROR ou CRITICAL : les deux nombres sont donc différents.
