/* EV Charging Portugal — adaptador de mapas público.
   Implementa a interface MapHelpers.mountMap usada pela página sobre
   MapLibre GL JS (BSD-3-Clause) com tiles vetoriais OpenFreeMap
   (dados © OpenStreetMap contributors, ODbL). Sem chaves de API. */
var MapHelpers = (() => {
  "use strict";
  var STYLE_URL = "https://tiles.openfreemap.org/styles/liberty";

  function fixFonts(layer) {
    var l = JSON.parse(JSON.stringify(layer));
    if (l.layout && l.layout["text-font"]) {
      l.layout["text-font"] = ["Noto Sans Bold"];
    }
    return l;
  }

  function mountMap(container, options, onUnavailable) {
    if (typeof maplibregl === "undefined" || !container) {
      if (onUnavailable) onUnavailable(new Error("MapLibre indisponível"));
      return null;
    }
    var places = options.places || [];
    var overlays = options.overlays || [];
    var map;
    try {
      map = new maplibregl.Map({
        container: container,
        style: STYLE_URL,
        center: [options.center.lng, options.center.lat],
        zoom: options.zoom,
        attributionControl: { compact: true }
      });
    } catch (e) {
      if (onUnavailable) onUnavailable(e);
      return null;
    }
    map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-right");
    var loaded = false;
    var pendingVis = {};
    var selected = -1;
    var appliedSelected = -1;
    /* Anel à volta do posto selecionado, como na pré-visualização:
       círculo de raio 15, contorno azul de 3px, sem preenchimento. */
    function applySelected() {
      if (!loaded || !places.length || !map.getSource("places")) return;
      if (appliedSelected > -1) {
        map.setFeatureState({ source: "places", id: appliedSelected }, { selected: false });
      }
      if (selected > -1) {
        map.setFeatureState({ source: "places", id: selected }, { selected: true });
      }
      appliedSelected = selected;
    }
    var popup = new maplibregl.Popup({ closeButton: false, closeOnClick: false, offset: 14, maxWidth: "min(340px, calc(100vw - 32px))" });

    map.on("error", function (e) {
      if (!loaded && onUnavailable) onUnavailable(e && e.error);
    });

    map.on("load", function () {
      loaded = true;
      /* Locais (postos) como camada própria para clique/tooltip;
         os discos coloridos vêm nos overlays da página. */
      if (places.length) {
        map.addSource("places", {
          type: "geojson",
          promoteId: "index",
          data: {
            type: "FeatureCollection",
            features: places.map(function (p, i) {
              return { type: "Feature",
                geometry: { type: "Point", coordinates: [p.lng, p.lat] },
                properties: { index: i, label: p.label || "" } };
            })
          }
        });
        map.addLayer({ id: "places-hit", type: "circle", source: "places",
          paint: { "circle-radius": 14, "circle-opacity": 0 } });
      }
      overlays.forEach(function (o) {
        if (!map.getSource(o.id)) map.addSource(o.id, { type: "geojson", data: o.data });
        (o.layers || []).forEach(function (layer) {
          var l = fixFonts(layer);
          l.source = o.id;
          if (pendingVis[l.id] !== undefined) {
            l.layout = l.layout || {};
            l.layout.visibility = pendingVis[l.id] ? "visible" : "none";
          }
          if (!map.getLayer(l.id)) {
            try { map.addLayer(l); } catch (e) { /* camada inválida: ignora */ }
          }
        });
      });
      /* Anel de seleção por cima dos discos de preço. */
      if (places.length && !map.getLayer("places-selected")) {
        map.addLayer({ id: "places-selected", type: "circle", source: "places",
          paint: {
            "circle-radius": ["case", ["boolean", ["feature-state", "selected"], false], 15, 7],
            "circle-color": "#1d4ed8",
            "circle-opacity": 0,
            "circle-stroke-width": ["case", ["boolean", ["feature-state", "selected"], false], 3, 2],
            "circle-stroke-color": "#1d4ed8",
            "circle-stroke-opacity": ["case", ["boolean", ["feature-state", "selected"], false], 1, 0]
          } });
      }
      applySelected();
    });

    function placeIndexAt(point) {
      if (!loaded || !places.length) return null;
      var layers = ["price-discs", "price-centres", "places-hit"]
        .filter(function (id) { return map.getLayer(id); });
      if (!layers.length) return null;
      var feats = map.queryRenderedFeatures(point, { layers: layers });
      if (!feats.length) return null;
      /* O disco por cima (maior sort) é o posto visível no local. */
      feats.sort(function (a, b) {
        return (b.properties.sort || 0) - (a.properties.sort || 0);
      });
      var idx = feats[0].properties.index;
      return idx === undefined ? null : Number(idx);
    }

    map.on("click", function (e) {
      if (!options.onSelectPlace) return;
      var idx = placeIndexAt(e.point);
      selected = idx === null ? -1 : idx;
      applySelected();
      options.onSelectPlace(idx);
    });
    map.on("mousemove", function (e) {
      if (!options.tooltip) return;
      var idx = placeIndexAt(e.point);
      if (idx === null) { popup.remove(); map.getCanvas().style.cursor = ""; return; }
      map.getCanvas().style.cursor = "pointer";
      var text = options.tooltip({ properties: { index: idx } });
      if (text) popup.setLngLat(e.lngLat).setText(text).addTo(map);
      else popup.remove();
    });
    map.on("mouseout", function () { popup.remove(); });

    return {
      destroy: function () { try { popup.remove(); map.remove(); } catch (e) {} },
      getView: function () {
        var c = map.getCenter();
        return { lat: c.lat, lng: c.lng, zoom: map.getZoom(),
                 bearing: map.getBearing(), pitch: map.getPitch() };
      },
      isMoving: function () { return map.isMoving(); },
      project: function (lat, lng) {
        var p = map.project([lng, lat]);
        return { x: p.x, y: p.y };
      },
      unproject: function (x, y) {
        var ll = map.unproject([x, y]);
        return { lat: ll.lat, lng: ll.lng };
      },
      selectPlace: function (i) { selected = (i === null || i === undefined || i < 0) ? -1 : i; applySelected(); },
      setLayerVisibility: function (id, visible) {
        pendingVis[id] = !!visible;
        if (!loaded || !map.getLayer(id)) return false;
        map.setLayoutProperty(id, "visibility", visible ? "visible" : "none");
        return true;
      }
    };
  }

  return { mountMap: mountMap };
})();
