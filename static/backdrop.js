// The smoke behind the page: "Flue" from getlayers.ai, with its shader unchanged.
// Added here: the smoke hurries while the chatbot works, and a gust goes through it when an answer arrives.
const CONFIG = {
  bgColor: '#1e1216', colorA: '#603742', colorB: '#a6576b', colorC: '#c79da6', colorD: '#ebdfe1',
  scale: 0.2, speed: 0.33, flow: 0.02, roughness: 0.28, lacunarity: 2.83, smokeScale: 1.39, curl: 0.84, curlScale: 1.48,
  rise: 0.08, slender: 0.44, width: 1.59, spread: 1.86, lean: 0.57, density: 1.16, contrast: 2.05, midpoint: 0.74,
  glow: 1.27, sink: 0.17, grain: 0.12, grainAnim: 0, dither: 1.56, vignette: 0.21,
  pointerRadius: 0.34, draft: 3.2, pointerStrength: 0.28, parallax: 0.0253,
};

const VERT = `#version 300 es
void main() {
  vec2 p = vec2((gl_VertexID << 1) & 2, gl_VertexID & 2);
  gl_Position = vec4(p * 2.0 - 1.0, 0.0, 1.0);
}`;

const FRAG = `#version 300 es
precision highp float;
out vec4 fragColor;

uniform vec2  iResolution;
uniform float iTime;
uniform vec2  iMouse;      // the body node, in the same space as uv
uniform vec2  iMouseVel;   // lead node minus body node
uniform vec2  iMouseWake;  // a third, much slower node: the tail of the trail

uniform vec3  uBgColor, uColorA, uColorB, uColorC, uColorD;
uniform float uScale, uSpeed, uFlow, uRoughness, uLacunarity;
uniform float uSmokeScale, uCurl, uCurlScale, uRise, uSlender;
uniform float uWidth, uSpread, uLean, uDensity;
uniform float uContrast, uMidpoint, uGlow, uSink;
uniform float uGrain, uGrainAnim, uDither, uVignette;
uniform float uPointerRadius, uDraft, uPointerStrength, uParallax;
#define OCTAVES 3
#define TRAIL_TAPS 6

vec2 hash2(vec2 p) {
  p = vec2(dot(p, vec2(127.1, 311.7)), dot(p, vec2(269.5, 183.3)));
  return -1.0 + 2.0 * fract(sin(p) * 43758.5453123);
}

float snoise(vec2 p) {
  const float K1 = 0.366025404, K2 = 0.211324865;
  vec2 i = floor(p + (p.x + p.y) * K1);
  vec2 a = p - i + (i.x + i.y) * K2;
  float m = step(a.y, a.x);
  vec2 o = vec2(m, 1.0 - m);
  vec2 b = a - o + K2;
  vec2 c = a - 1.0 + 2.0 * K2;
  vec3 h = max(0.5 - vec3(dot(a, a), dot(b, b), dot(c, c)), 0.0);
  vec3 n = h * h * h * h * vec3(dot(a, hash2(i)), dot(b, hash2(i + o)), dot(c, hash2(i + 1.0)));
  return dot(n, vec3(70.0));
}

float fbm(vec2 p) {
  float v = 0.0, amp = 0.5;
  for (int i = 0; i < OCTAVES; i++) {
    v += amp * snoise(p);
    p *= uLacunarity;
    amp *= uRoughness;
  }
  return v;
}

// a tapered trail between the slow wake node and the body node
float trail(vec2 uv, float radius) {
  vec2 wob = vec2(snoise(uv * 1.7 + vec2(0.0, iTime * 0.05)),
                  snoise(uv * 1.7 + vec2(4.3, -iTime * 0.04)));
  uv += wob * radius * 0.18;
  float a = 0.0, wsum = 0.0;
  float r2 = max(1e-4, radius * radius);
  for (int i = 0; i < TRAIL_TAPS; i++) {
    float k = float(i) / float(TRAIL_TAPS - 1);
    vec2 c = mix(iMouseWake, iMouse, k);
    vec2 dd = uv - c;
    float w = mix(0.30, 1.0, k);
    a += w * exp(-dot(dd, dd) / r2);
    wsum += w;
  }
  return a / wsum;
}

// the curl of a scalar potential: a flow that folds the smoke and never bunches it up
float potential(vec2 p) {
  return snoise(p) + 0.5 * snoise(p * 2.03 + vec2(3.7, -1.9));
}
vec2 curl(vec2 p, float e) {
  float nx1 = potential(p + vec2(0.0, e));
  float nx2 = potential(p - vec2(0.0, e));
  float ny1 = potential(p + vec2(e, 0.0));
  float ny2 = potential(p - vec2(e, 0.0));
  return vec2(nx1 - nx2, ny2 - ny1) / (2.0 * e);
}

vec3 ramp4(float t) {
  vec3 c = mix(uColorA, uColorB, smoothstep(0.00, 0.36, t));
  c = mix(c, uColorC, smoothstep(0.32, 0.70, t));
  c = mix(c, uColorD, smoothstep(0.66, 1.00, t));
  return c;
}

float triDither(vec2 fc) {
  float a = fract(sin(dot(fc, vec2(12.9898, 78.233))) * 43758.5453);
  float b = fract(sin(dot(fc + 17.0, vec2(12.9898, 78.233))) * 43758.5453);
  return (a + b - 1.0) / 255.0;
}

float houseGrain(vec2 fc) {
  uvec2 q = uvec2(fc) * uvec2(1597334677u, 3812015801u)
          + uint(floor(iTime * 24.0 * uGrainAnim)) * 2654435769u;
  uint n = q.x ^ q.y; n = n * 1664525u + 1013904223u; n ^= n >> 16u; n *= 2246822519u; n ^= n >> 13u;
  float a = float(n & 0xffffu) / 65535.0;
  n *= 3266489917u; n ^= n >> 16u;
  float b = float(n & 0xffffu) / 65535.0;
  return a + b - 1.0;
}

void main() {
  vec2 uv = (gl_FragCoord.xy - 0.5 * iResolution) / iResolution.y;
  float t = iTime * uSpeed;
  float tr = trail(uv, uPointerRadius);
  vec2 p = (uv - iMouse * uParallax) * uScale;

  // the smoke climbs, and the hand's draught is added to its velocity
  vec2 sp = p + vec2(0.0, -t * uRise);
  vec2 c = curl(sp * uCurlScale + vec2(0.0, t * uFlow), 0.14) * uCurl;
  c += iMouseVel * uDraft * tr;
  vec2 mp = vec2(sp.x, sp.y * uSlender) * uSmokeScale + c;
  float dens = fbm(mp) * 0.5 + 0.5;

  // the corridor it climbs, leaning toward the pointer
  float h = uv.y + 0.55;
  float lean = iMouse.x * uLean * clamp(h, 0.0, 1.6);
  float width = max(0.06, uWidth * (0.45 + uSpread * clamp(h, 0.0, 1.8)));
  float xr = (uv.x - lean) / width;
  float corridor = exp(-xr * xr);
  float cool = smoothstep(-0.65, 0.85, uv.y);
  float smoke = dens * corridor * mix(1.0, 0.30, cool) * uDensity;
  float f = clamp((smoke - uMidpoint) * uContrast + 0.5 + tr * uPointerStrength * 0.30, 0.0, 1.0);

  vec3 col = ramp4(f);
  col += uColorD * uGlow * pow(f, 4.0);
  col = mix(uBgColor, col, smoothstep(0.0, max(0.01, uSink), f) * 0.90 + 0.10);
  col *= 1.0 - uVignette * dot(uv, uv);
  { float hgL = clamp(dot(col, vec3(0.299, 0.587, 0.114)), 0.0, 1.0);
    col += houseGrain(gl_FragCoord.xy) * uGrain * mix(1.0, 4.0 * hgL * (1.0 - hgL), 0.6); }
  col += triDither(gl_FragCoord.xy) * uDither;
  fragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}`;

const canvas = document.getElementById('backdrop');
const gl = canvas.getContext('webgl2', { alpha: false, antialias: false, depth: false, stencil: false });
const still = matchMedia('(prefers-reduced-motion: reduce)');
let places, busy = false, hurry = 0, gust = 0, clock = 0, last = 0;
const mouse = { x: 0, y: 0, ax: 0, ay: 0, wx: 0, wy: 0, tx: 0, ty: 0 };

export function working(on) { busy = on; }
export function blow() { gust = 1; }

function compile(type, source) {
  const s = gl.createShader(type);
  gl.shaderSource(s, source); gl.compileShader(s);
  if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
  return s;
}
function setup() {
  const program = gl.createProgram();
  gl.attachShader(program, compile(gl.VERTEX_SHADER, VERT));
  gl.attachShader(program, compile(gl.FRAGMENT_SHADER, FRAG));
  gl.linkProgram(program); gl.useProgram(program);
  gl.bindVertexArray(gl.createVertexArray());
  places = Object.fromEntries(['iResolution', 'iTime', 'iMouse', 'iMouseVel', 'iMouseWake'].map(n => [n, gl.getUniformLocation(program, n)]));
  for (const [key, value] of Object.entries(CONFIG)) {
    const place = gl.getUniformLocation(program, 'u' + key[0].toUpperCase() + key.slice(1));
    if (typeof value === 'number') gl.uniform1f(place, value);
    else gl.uniform3fv(place, [1, 3, 5].map(i => parseInt(value.slice(i, i + 2), 16) / 255));
  }
  resize();
}
function resize() {
  canvas.width = innerWidth; canvas.height = innerHeight;
  gl.viewport(0, 0, canvas.width, canvas.height);
  gl.uniform2f(places.iResolution, canvas.width, canvas.height);
  draw();
}
function draw() {
  gl.uniform1f(places.iTime, clock);
  gl.uniform2f(places.iMouse, mouse.x, mouse.y);
  gl.uniform2f(places.iMouseVel, mouse.ax - mouse.x + gust * .25, mouse.ay - mouse.y + gust * .5);
  gl.uniform2f(places.iMouseWake, mouse.wx, mouse.wy);
  gl.drawArrays(gl.TRIANGLES, 0, 3);
}
function frame(now) {
  requestAnimationFrame(frame);
  // at most 60 pictures a second, and 30 while the model needs the same graphics chip
  if (still.matches || now - last < (busy ? 30 : 15)) return;
  const ms = Math.min(now - last, 50), s = ms * .06;
  last = now;
  hurry += ((busy ? 1 : 0) - hurry) * .04 * s;
  gust *= Math.exp(-ms / 700);
  clock += ms * .001 * (1 + 11 * hurry);
  mouse.ax += (mouse.tx - mouse.ax) * .105 * s; mouse.ay += (mouse.ty - mouse.ay) * .105 * s;
  mouse.x += (mouse.ax - mouse.x) * .043 * s; mouse.y += (mouse.ay - mouse.y) * .043 * s;
  mouse.wx += (mouse.x - mouse.wx) * .017 * s; mouse.wy += (mouse.y - mouse.wy) * .017 * s;
  draw();
}
const aim = e => { mouse.tx = (e.clientX / innerWidth - .5) * innerWidth / innerHeight; mouse.ty = .5 - e.clientY / innerHeight; };
if (gl) {
  setup();
  let queued = false;
  addEventListener('resize', () => {
    if (queued) return;
    queued = true; requestAnimationFrame(() => { queued = false; resize(); });
  }, { passive: true });
  addEventListener('pointermove', aim, { passive: true });
  addEventListener('pointerdown', aim, { passive: true });
  canvas.addEventListener('webglcontextlost', e => e.preventDefault());
  canvas.addEventListener('webglcontextrestored', setup);
  requestAnimationFrame(frame);
}
