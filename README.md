# motostatix-visuels

Photos de profil et points d'ergonomie des fiches modèles de [motostatix.com](https://www.motostatix.com).

- `requests/` : demandes de collecte par lot (modèles à illustrer).
- `collecte.yml` : recherche des photos candidates, détourage, cadrage sur le fond MotoStatix (une branche `visuels-sources/lotNN` par lot).
- `transfert/` : images validées et points d'ergonomie, récupérés par la base du site.

Les photos proviennent de sources publiques (sites de fiches techniques, dossiers de presse constructeurs) ; la source de chaque image est conservée dans `transfert/rows.json`.
