#version 460 core
#include <flutter/runtime_effect.glsl>

precision mediump float;

uniform vec2 uSize;       // floats 0-1: canvas size in logical pixels
uniform float uTime;      // float 2: seconds x 0.35, wrapped into [0, 600)
uniform float uScale;     // float 3: pattern cells across the shorter side
uniform float uIntensity; // float 4: 0..1
uniform vec4 uColorA;     // floats 5-8: straight RGBA 0..1
uniform vec4 uColorB;     // floats 9-12
uniform vec4 uColorC;     // floats 13-16

out vec4 fragColor;

float causticField(vec2 p, float t) {
  vec2 q = p;
  for (int i = 1; i <= 4; i++) {
    float fi = float(i);
    q += vec2(
      0.42 / fi * sin(fi * q.y + t * (0.55 + 0.12 * fi) + 1.7 * fi),
      0.42 / fi * cos(fi * q.x - t * (0.47 + 0.10 * fi) + 0.9 * fi)
    );
  }
  float v = sin(q.x * 3.1) * sin(q.y * 3.1);
  return pow(1.0 - abs(v), 10.0);
}

void main() {
  vec2 frag = FlutterFragCoord().xy;
  vec2 p = frag / min(uSize.x, uSize.y) * uScale;
  float a = causticField(p, uTime);
  float b = causticField(p * 1.37 + vec2(3.1, 1.3), uTime * 0.8 + 11.0);
  float ridge = clamp(a * 0.65 + b * 0.45, 0.0, 1.0);
  float glint = smoothstep(0.82, 1.0, a * b * 1.6);
  float g = clamp(frag.y / uSize.y, 0.0, 1.0);
  vec3 col = mix(uColorA.rgb, uColorB.rgb, g);
  col = mix(col, uColorC.rgb, glint * 0.6);
  float alpha = (ridge * mix(uColorA.a, uColorB.a, g) + glint * uColorC.a) * uIntensity;
  alpha = clamp(alpha, 0.0, 1.0);
  fragColor = vec4(col * alpha, alpha);
}
