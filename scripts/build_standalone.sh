#!/bin/sh
# Self-contained copy of the site for hosts that block external tiles/fonts/stylesheets
# (e.g. a sandboxed page host). Output: dist/standalone/
set -e
cd "$(dirname "$0")/.."
rm -rf dist/standalone && mkdir -p dist/standalone
cp -R web/index.html web/app.js web/engine.js web/offstreet.js web/greenp.js web/style.css web/live dist/standalone/
mkdir -p dist/standalone/data
cp -R web/data/tiles web/data/search web/data/offstreet web/data/meta.json web/data/qa_conflicts.json dist/standalone/data/
[ -f web/data/greenp.json ] && cp web/data/greenp.json dist/standalone/data/
[ -f web/data/operator_rates.json ] && cp web/data/operator_rates.json dist/standalone/data/
curl -sfL https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.css -o dist/standalone/maplibre-gl.css
cd dist/standalone
sed -i.bak \
  -e 's#<html lang="en">#<html lang="en" data-mode="standalone">#' \
  -e 's#https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.css#maplibre-gl.css#' \
  -e 's#, viewport-fit=cover##' \
  -e 's#Basemap © <a href="https://openfreemap.org">OpenFreeMap</a>, © <a href="https://www.openmaptiles.org/">OpenMapTiles</a>, data © <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>.#This standalone copy draws streets from the Toronto Centreline (no external basemap). Closures and events are a snapshot from the build date.#' \
  -e 's#<a href="data/export/toronto-curblr.json.gz">toronto-curblr.json.gz</a>#toronto-curblr.json.gz (in the project repository)#' \
  -e 's#<a href="data/export/toronto-offstreet.geojson">toronto-offstreet.geojson</a>#toronto-offstreet.geojson (in the project repository)#' \
  index.html
rm index.html.bak
echo "files: $(find . -type f | wc -l)  size: $(du -sh . | cut -f1)"
