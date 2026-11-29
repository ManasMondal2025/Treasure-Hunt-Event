(function () {
  'use strict';

  // Approximate affine fit from Pond 2's corners and two nearby footprints on
  // the 1446 × 1088 blueprint. The artwork is not a surveyed map.
  // © OpenStreetMap contributors: https://www.openstreetmap.org/copyright
  // Reference ways: 1257962727 (pond), 358149697 and 358149952 (buildings).
  function project(lat, lng) {
    if (!Number.isFinite(lat) || !Number.isFinite(lng)) return null;
    var east = (lng - 88.3533) * 10000;
    var north = (lat - 22.63) * 10000;
    var xPct = (796.407 + 37.198 * east - 2.191 * north) / 1446 * 100;
    var yPct = (480.209 + 0.164 * east - 41.271 * north) / 1088 * 100;
    return xPct >= 0 && xPct <= 100 && yPct >= 0 && yPct <= 100 ? { xPct: xPct, yPct: yPct } : null;
  }

  function containedImage(viewWidth, viewHeight, imageWidth, imageHeight) {
    var scale = Math.min(viewWidth / imageWidth, viewHeight / imageHeight);
    var width = imageWidth * scale, height = imageHeight * scale;
    return { left: (viewWidth - width) / 2, top: (viewHeight - height) / 2,
      width: width, height: height };
  }

  window.P27CampusMap = { project: project, containedImage: containedImage };
})();
