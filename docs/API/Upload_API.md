# Upload API — SCRUM-15

## Description
API Flask permettant de téléverser des fichiers de logs CSV et JSON.

## Endpoint
POST /upload

## Fonctionnalités
- Acceptation des fichiers CSV et JSON.
- Validation du format.
- Taille maximale : 50 MB.
- Génération d'un identifiant unique.
- Extraction des colonnes.
- Aperçu des 10 premières lignes.
- Gestion des erreurs.

## Réponses HTTP
| Code | Description |
|---|---|
| 201 | Upload réussi |
| 400 | Fichier absent, vide ou invalide |
| 413 | Fichier trop volumineux |
| 415 | Format non autorisé |
| 500 | Erreur de stockage |

## Documentation interactive
http://localhost:5000/apidocs/

## Exemple
POST /upload
Content-Type: multipart/form-data
Field: file

