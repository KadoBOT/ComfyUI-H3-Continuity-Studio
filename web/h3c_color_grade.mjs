// Pure ES module for per-clip primary color grading, `.cube` 1D/3D LUT parsing,
// WebGL2 real-time shader preview, and CSS filter fallback.

export const MAX_LUT_3D_SIZE = 65;
export const MIN_LUT_3D_SIZE = 2;
export const MAX_LUT_1D_SIZE = 65536;
export const MIN_LUT_1D_SIZE = 2;

export const DEFAULT_COLOR_GRADE = Object.freeze({
  exposure: 0,
  contrast: 1,
  saturation: 1,
  temperature: 0,
  tint: 0,
  lift: Object.freeze([0, 0, 0]),
  gamma: Object.freeze([1, 1, 1]),
  gain: Object.freeze([1, 1, 1]),
  lut_name: null,
  lut_intensity: 1,
  enabled: true,
});

export const COLOR_GRADE_SCALAR_RANGES = Object.freeze({
  exposure: [-4, 4],
  contrast: [0, 3],
  saturation: [0, 3],
  temperature: [-1, 1],
  tint: [-1, 1],
  lut_intensity: [0, 1],
});

export const COLOR_GRADE_RGB_RANGES = Object.freeze({
  lift: [-1, 1],
  gamma: [0.1, 4],
  gain: [0, 4],
});

const GRADE_EPS = 1e-6;

function clamp(v, lo, hi) {
  return Math.max(lo, Math.min(hi, v));
}

function round6(v) {
  return Math.round(v * 1e6) / 1e6;
}

export function validateLutName(raw) {
  if (raw == null) return null;
  if (typeof raw !== 'string') return null;
  if (/[\x00-\x1f\x7f]/.test(raw)) return null;
  const name = raw.trim();
  if (!name) return null;
  if (name.includes('/') || name.includes('\\') || name.includes('..') || name.includes(':')) return null;
  if (name === '.' || name === '..' || name.startsWith('.')) return null;
  if (!name.toLowerCase().endsWith('.cube')) return null;
  if (name.length > 255) return null;
  return name;
}

function normalizeTriplet(raw, fallback, [lo, hi]) {
  if (!Array.isArray(raw) || raw.length !== 3) return [...fallback];
  return raw.map((item, idx) => {
    const n = Number(item);
    return Number.isFinite(n) ? round6(clamp(n, lo, hi)) : fallback[idx];
  });
}

export function cloneDefaultColorGrade() {
  return {
    exposure: 0,
    contrast: 1,
    saturation: 1,
    temperature: 0,
    tint: 0,
    lift: [0, 0, 0],
    gamma: [1, 1, 1],
    gain: [1, 1, 1],
    lut_name: null,
    lut_intensity: 1,
    enabled: true,
  };
}

export function normalizeColorGrade(raw) {
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null;
  const out = {};
  for (const [key, [lo, hi]] of Object.entries(COLOR_GRADE_SCALAR_RANGES)) {
    const val = raw[key];
    const num = val == null ? DEFAULT_COLOR_GRADE[key] : Number(val);
    out[key] = Number.isFinite(num) ? round6(clamp(num, lo, hi)) : DEFAULT_COLOR_GRADE[key];
  }
  for (const [key, bounds] of Object.entries(COLOR_GRADE_RGB_RANGES)) {
    out[key] = normalizeTriplet(raw[key], DEFAULT_COLOR_GRADE[key], bounds);
  }
  out.lut_name = validateLutName(raw.lut_name);
  out.enabled = raw.enabled === false ? false : true;
  return out;
}

export function hasPrimaryGradeAdjustments(grade) {
  if (!grade || typeof grade !== 'object' || grade.enabled === false) return false;
  for (const key of ['exposure', 'contrast', 'saturation', 'temperature', 'tint']) {
    const v = Number(grade[key] ?? DEFAULT_COLOR_GRADE[key]);
    if (Number.isFinite(v) && Math.abs(v - DEFAULT_COLOR_GRADE[key]) > GRADE_EPS) return true;
  }
  for (const key of ['lift', 'gamma', 'gain']) {
    const vec = grade[key];
    const def = DEFAULT_COLOR_GRADE[key];
    if (Array.isArray(vec) && vec.length === 3) {
      for (let i = 0; i < 3; i += 1) {
        if (Number.isFinite(Number(vec[i])) && Math.abs(Number(vec[i]) - def[i]) > GRADE_EPS) return true;
      }
    }
  }
  return false;
}

export function isColorGradeActive(grade) {
  if (!grade || typeof grade !== 'object' || grade.enabled === false) return false;
  if (hasPrimaryGradeAdjustments(grade)) return true;
  const lutName = validateLutName(grade.lut_name);
  const intensity = Number(grade.lut_intensity ?? 1);
  return Boolean(lutName && Number.isFinite(intensity) && intensity > GRADE_EPS);
}

export function normalizeLookLut(raw) {
  if (raw == null) return null;
  if (typeof raw === 'string') {
    const name = validateLutName(raw);
    return name ? { lut_name: name, lut_intensity: 1, enabled: true } : null;
  }
  if (typeof raw !== 'object' || Array.isArray(raw)) return null;
  const name = validateLutName(raw.lut_name);
  if (!name) return null;
  const intensityNum = raw.lut_intensity == null ? 1 : Number(raw.lut_intensity);
  const lut_intensity = Number.isFinite(intensityNum) ? round6(clamp(intensityNum, 0, 1)) : 1;
  const enabled = raw.enabled === false ? false : true;
  return { lut_name: name, lut_intensity, enabled };
}

export function isLookLutActive(lookLut) {
  if (!lookLut || typeof lookLut !== 'object' || lookLut.enabled === false) return false;
  const name = validateLutName(lookLut.lut_name);
  const intensity = Number(lookLut.lut_intensity ?? 1);
  return Boolean(name && Number.isFinite(intensity) && intensity > GRADE_EPS);
}

// ---------------------------------------------------------------------------
// Adobe/Iridas .cube 1D/3D LUT parser
// ---------------------------------------------------------------------------

export function parseCubeLut(text, { name = '', max3dSize = MAX_LUT_3D_SIZE, max1dSize = MAX_LUT_1D_SIZE } = {}) {
  if (typeof text !== 'string') throw new Error('LUT content must be a string');
  if (text.includes('\0')) throw new Error('LUT content contains null bytes');

  let title = '';
  let size1d = null;
  let size3d = null;
  let domainMin = [0, 0, 0];
  let domainMax = [1, 1, 1];
  const values = [];

  const lines = text.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    let rawLine = lines[i];
    if (i === 0 && rawLine.charCodeAt(0) === 0xfeff) rawLine = rawLine.slice(1);
    const hashIdx = rawLine.indexOf('#');
    if (hashIdx >= 0) rawLine = rawLine.slice(0, hashIdx);
    const line = rawLine.trim();
    if (!line) continue;

    const parts = line.split(/\s+/);
    const kw = parts[0].toUpperCase();

    if (kw === 'TITLE') {
      let rest = line.slice(parts[0].length).trim();
      if (rest.length >= 2 && rest.startsWith('"') && rest.endsWith('"')) rest = rest.slice(1, -1);
      title = rest;
      continue;
    }
    if (kw === 'LUT_1D_SIZE') {
      if (size1d !== null || parts.length !== 2) throw new Error(`Malformed LUT_1D_SIZE on line ${i + 1}`);
      const n = Number.parseInt(parts[1], 10);
      if (!Number.isInteger(n) || String(n) !== parts[1] || n < MIN_LUT_1D_SIZE || n > max1dSize) {
        throw new Error(`LUT_1D_SIZE ${parts[1]} out of range [${MIN_LUT_1D_SIZE}, ${max1dSize}]`);
      }
      size1d = n;
      continue;
    }
    if (kw === 'LUT_3D_SIZE') {
      if (size3d !== null || parts.length !== 2) throw new Error(`Malformed LUT_3D_SIZE on line ${i + 1}`);
      const n = Number.parseInt(parts[1], 10);
      if (!Number.isInteger(n) || String(n) !== parts[1] || n < MIN_LUT_3D_SIZE || n > max3dSize) {
        throw new Error(`LUT_3D_SIZE ${parts[1]} out of range [${MIN_LUT_3D_SIZE}, ${max3dSize}]`);
      }
      size3d = n;
      continue;
    }
    if (kw === 'DOMAIN_MIN' || kw === 'DOMAIN_MAX') {
      if (parts.length !== 4) throw new Error(`Malformed ${kw} on line ${i + 1}`);
      const trip = [Number(parts[1]), Number(parts[2]), Number(parts[3])];
      if (!trip.every(Number.isFinite)) throw new Error(`Non-finite ${kw} on line ${i + 1}`);
      if (kw === 'DOMAIN_MIN') domainMin = trip;
      else domainMax = trip;
      continue;
    }
    if (kw === 'LUT_1D_INPUT_RANGE' || kw === 'LUT_3D_INPUT_RANGE') {
      if (parts.length !== 3) throw new Error(`Malformed ${kw} on line ${i + 1}`);
      const lo = Number(parts[1]);
      const hi = Number(parts[2]);
      if (!Number.isFinite(lo) || !Number.isFinite(hi)) throw new Error(`Non-finite ${kw} on line ${i + 1}`);
      domainMin = [lo, lo, lo];
      domainMax = [hi, hi, hi];
      continue;
    }

    if (parts.length !== 3) throw new Error(`Malformed LUT entry on line ${i + 1}`);
    const r = Number(parts[0]);
    const g = Number(parts[1]);
    const b = Number(parts[2]);
    if (!Number.isFinite(r) || !Number.isFinite(g) || !Number.isFinite(b)) {
      throw new Error(`Non-finite LUT value on line ${i + 1}`);
    }
    values.push(r, g, b);
  }

  if (size1d !== null && size3d !== null) throw new Error('LUT declares both LUT_1D_SIZE and LUT_3D_SIZE');
  if (size1d === null && size3d === null) throw new Error('LUT missing LUT_1D_SIZE or LUT_3D_SIZE');
  for (let c = 0; c < 3; c += 1) {
    if (domainMin[c] >= domainMax[c]) throw new Error('LUT DOMAIN_MIN must be less than DOMAIN_MAX');
  }

  const kind = size3d !== null ? '3D' : '1D';
  const size = size3d !== null ? size3d : size1d;
  const expectedEntries = kind === '3D' ? size * size * size : size;
  if (values.length !== expectedEntries * 3) {
    throw new Error(`${kind} LUT size ${size} requires ${expectedEntries} entries, found ${values.length / 3}`);
  }

  // Pack RGBA Uint8Array (and Float32Array) for WebGL2 compatibility across all GPUs/ANGLE backends
  const dataFloat = new Float32Array(values);
  const dataRgba8 = new Uint8Array(expectedEntries * 4);
  for (let idx = 0; idx < expectedEntries; idx += 1) {
    dataRgba8[idx * 4] = Math.round(clamp(values[idx * 3], 0, 1) * 255);
    dataRgba8[idx * 4 + 1] = Math.round(clamp(values[idx * 3 + 1], 0, 1) * 255);
    dataRgba8[idx * 4 + 2] = Math.round(clamp(values[idx * 3 + 2], 0, 1) * 255);
    dataRgba8[idx * 4 + 3] = 255;
  }

  return {
    name,
    title: title || name.replace(/\.cube$/i, ''),
    kind,
    size,
    domainMin,
    domainMax,
    dataFloat,
    dataRgba8,
  };
}

// ---------------------------------------------------------------------------
// CSS filter fallback when WebGL2 is unavailable
// ---------------------------------------------------------------------------

export function buildCssFilterFallback(grade) {
  if (!isColorGradeActive(grade)) return '';
  const g = normalizeColorGrade(grade);
  if (!g || g.enabled === false) return '';

  const parts = [];
  const gainAvg = (g.gain[0] + g.gain[1] + g.gain[2]) / 3;
  const liftAvg = (g.lift[0] + g.lift[1] + g.lift[2]) / 3;
  const gammaAvg = (g.gamma[0] + g.gamma[1] + g.gamma[2]) / 3;
  const brightness = clamp(Math.pow(2, g.exposure * 0.5) * gainAvg * (1 + liftAvg * 0.4) * Math.pow(gammaAvg, 0.35), 0.1, 4);
  if (Math.abs(brightness - 1) > 0.005) parts.push(`brightness(${brightness.toFixed(3)})`);
  if (Math.abs(g.contrast - 1) > 0.005) parts.push(`contrast(${clamp(g.contrast, 0, 3).toFixed(3)})`);
  if (Math.abs(g.saturation - 1) > 0.005) parts.push(`saturate(${clamp(g.saturation, 0, 3).toFixed(3)})`);
  if (g.temperature > 0.01) parts.push(`sepia(${clamp(g.temperature * 0.35, 0, 0.5).toFixed(3)})`);
  const hueDeg = (-g.temperature * 14) + (g.tint * 22);
  if (Math.abs(hueDeg) > 0.5) parts.push(`hue-rotate(${hueDeg.toFixed(1)}deg)`);
  return parts.join(' ');
}

// ---------------------------------------------------------------------------
// WebGL2 Real-Time Primary Grade + 3D LUT Shader Renderer
// ---------------------------------------------------------------------------

const VERT_SRC = `#version 300 es
precision highp float;
const vec2 POS[4] = vec2[4](
  vec2(-1.0, -1.0),
  vec2( 1.0, -1.0),
  vec2(-1.0,  1.0),
  vec2( 1.0,  1.0)
);
out vec2 vUv;
void main() {
  vec2 p = POS[gl_VertexID];
  vUv = vec2(p.x * 0.5 + 0.5, 0.5 - p.y * 0.5);
  gl_Position = vec4(p, 0.0, 1.0);
}
`;

const FRAG_SRC = `#version 300 es
precision highp float;
precision highp sampler3D;

in vec2 vUv;
out vec4 fragColor;

uniform sampler2D uVideo;
uniform sampler3D uClipLut;
uniform sampler3D uLookLut;

uniform int uHasPrimary;
uniform float uExposure;
uniform float uContrast;
uniform float uSaturation;
uniform float uTemperature;
uniform float uTint;
uniform vec3 uLift;
uniform vec3 uGamma;
uniform vec3 uGain;

uniform int uHasClipLut;
uniform float uClipLutIntensity;
uniform float uClipLutSize;
uniform vec3 uClipDomainMin;
uniform vec3 uClipDomainMax;

uniform int uHasLookLut;
uniform float uLookLutIntensity;
uniform float uLookLutSize;
uniform vec3 uLookDomainMin;
uniform vec3 uLookDomainMax;

const vec3 LUMA_709 = vec3(0.2126729, 0.7151522, 0.0721750);

vec3 srgbToLinear(vec3 c) {
  vec3 v = clamp(c, 0.0, 1.0);
  vec3 lo = v / 12.92;
  vec3 hi = pow((v + 0.055) / 1.055, vec3(2.4));
  return mix(hi, lo, lessThanEqual(v, vec3(0.04045)));
}

vec3 linearToSrgb(vec3 c) {
  vec3 v = clamp(c, 0.0, 1.0);
  vec3 lo = v * 12.92;
  vec3 hi = 1.055 * pow(max(v, vec3(0.0)), vec3(1.0 / 2.4)) - 0.055;
  return clamp(mix(hi, lo, lessThanEqual(v, vec3(0.0031308))), 0.0, 1.0);
}

vec3 softGamutClampLinear(vec3 lin) {
  float y = clamp(dot(lin, LUMA_709), 0.0, 1.0);
  vec3 d = lin - vec3(y);
  float eps = 1e-6;
  vec3 alphaLow = mix(vec3(1e6), -vec3(y) / min(d, vec3(-eps)), lessThan(d, vec3(-eps)));
  vec3 alphaHigh = mix(vec3(1e6), (vec3(1.0) - vec3(y)) / max(d, vec3(eps)), greaterThan(d, vec3(eps)));
  vec3 m = min(alphaLow, alphaHigh);
  float alphaMax = max(0.0, min(m.r, min(m.g, m.b)));
  float knee = 0.96 * alphaMax;
  float maxAbsD = max(abs(d.r), max(abs(d.g), abs(d.b)));
  float alpha = 1.0;
  if (alphaMax < 1.0416667 && maxAbsD > eps && 1.0 > knee) {
    float headroom = max(alphaMax - knee, eps);
    float excess = max(1.0 - knee, 0.0);
    float compressed = knee + headroom * (1.0 - exp(-excess / headroom));
    alpha = min(compressed, alphaMax);
  }
  return clamp(vec3(y) + alpha * d, 0.0, 1.0);
}

vec3 sampleLut3D(sampler3D tex, vec3 rgb, float sz, vec3 dmin, vec3 dmax) {
  vec3 norm = clamp((rgb - dmin) / max(dmax - dmin, vec3(1e-6)), 0.0, 1.0);
  vec3 coord = (norm * (sz - 1.0) + 0.5) / sz;
  return clamp(texture(tex, coord).rgb, 0.0, 1.0);
}

void main() {
  vec4 src = texture(uVideo, vUv);
  vec3 c = clamp(src.rgb, 0.0, 1.0);

  if (uHasPrimary == 1) {
    if (abs(uExposure) > 1e-6 || abs(uTemperature) > 1e-6 || abs(uTint) > 1e-6) {
      vec3 lin = srgbToLinear(c);
      if (abs(uExposure) > 1e-6) {
        lin *= exp2(uExposure);
      }
      if (abs(uTemperature) > 1e-6 || abs(uTint) > 1e-6) {
        vec3 wb = vec3(
          1.0 + uTemperature * 0.25 + uTint * 0.08,
          1.0 - uTint * 0.16,
          1.0 - uTemperature * 0.25 + uTint * 0.08
        );
        lin *= wb;
      }
      lin = softGamutClampLinear(max(lin, vec3(0.0)));
      c = linearToSrgb(lin);
    }

    c *= uGain;
    c = c + uLift * (vec3(1.0) - c);
    c = clamp(c, 0.0, 1.0);
    vec3 invGamma = vec3(1.0) / max(uGamma, vec3(0.1));
    c = mix(vec3(0.0), pow(max(c, vec3(1e-7)), invGamma), greaterThan(c, vec3(0.0)));
    c = (c - 0.5) * uContrast + 0.5;
    float luma = dot(c, LUMA_709);
    c = vec3(luma) + (c - vec3(luma)) * uSaturation;
    c = clamp(c, 0.0, 1.0);
  }

  if (uHasClipLut == 1 && uClipLutIntensity > 1e-6) {
    vec3 mapped = sampleLut3D(uClipLut, c, uClipLutSize, uClipDomainMin, uClipDomainMax);
    c = clamp(mix(c, mapped, uClipLutIntensity), 0.0, 1.0);
  }

  if (uHasLookLut == 1 && uLookLutIntensity > 1e-6) {
    vec3 mapped = sampleLut3D(uLookLut, c, uLookLutSize, uLookDomainMin, uLookDomainMax);
    c = clamp(mix(c, mapped, uLookLutIntensity), 0.0, 1.0);
  }

  fragColor = vec4(c, src.a);
}
`;

function compileShader(gl, type, src) {
  const shader = gl.createShader(type);
  if (!shader) return null;
  gl.shaderSource(shader, src);
  gl.compileShader(shader);
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    gl.deleteShader(shader);
    return null;
  }
  return shader;
}

export class WebGL2ColorGradeRenderer {
  constructor(canvas, { onContextLost = null, onContextRestored = null } = {}) {
    this.canvas = canvas;
    this.gl = null;
    this.program = null;
    this.uniforms = {};
    this.videoTex = null;
    this.clipLutTex = null;
    this.lookLutTex = null;
    this.clipLutKey = null;
    this.lookLutKey = null;
    this.webgl2Available = false;
    this._onContextLostCb = typeof onContextLost === 'function' ? onContextLost : null;
    this._onContextRestoredCb = typeof onContextRestored === 'function' ? onContextRestored : null;
    this._handleContextLost = (ev) => {
      ev?.preventDefault?.();
      this.webgl2Available = false;
      this.videoTex = null;
      this.clipLutTex = null;
      this.lookLutTex = null;
      this.program = null;
      this.clipLutKey = null;
      this.lookLutKey = null;
      this._onContextLostCb?.();
    };
    this._handleContextRestored = () => {
      this.clipLutKey = null;
      this.lookLutKey = null;
      this._init();
      this._onContextRestoredCb?.();
    };
    if (this.canvas && typeof this.canvas.addEventListener === 'function') {
      this.canvas.addEventListener('webglcontextlost', this._handleContextLost, false);
      this.canvas.addEventListener('webglcontextrestored', this._handleContextRestored, false);
    }
    this._init();
  }

  invalidateLuts() {
    this.clipLutKey = null;
    this.lookLutKey = null;
  }

  _init() {
    if (!this.canvas || typeof this.canvas.getContext !== 'function') return;
    let gl = null;
    try {
      gl = this.canvas.getContext('webgl2', {
        alpha: false,
        antialias: false,
        depth: false,
        stencil: false,
        preserveDrawingBuffer: true,
        premultipliedAlpha: false,
      });
    } catch {
      gl = null;
    }
    if (!gl || typeof gl.texImage3D !== 'function') return;
    if (typeof gl.isContextLost === 'function' && gl.isContextLost()) return;

    const vs = compileShader(gl, gl.VERTEX_SHADER, VERT_SRC);
    const fs = compileShader(gl, gl.FRAGMENT_SHADER, FRAG_SRC);
    if (!vs || !fs) {
      if (vs) gl.deleteShader(vs);
      if (fs) gl.deleteShader(fs);
      return;
    }
    const program = gl.createProgram();
    gl.attachShader(program, vs);
    gl.attachShader(program, fs);
    gl.linkProgram(program);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      gl.deleteProgram(program);
      return;
    }

    this.gl = gl;
    this.program = program;
    const names = [
      'uVideo', 'uClipLut', 'uLookLut',
      'uHasPrimary', 'uExposure', 'uContrast', 'uSaturation', 'uTemperature', 'uTint',
      'uLift', 'uGamma', 'uGain',
      'uHasClipLut', 'uClipLutIntensity', 'uClipLutSize', 'uClipDomainMin', 'uClipDomainMax',
      'uHasLookLut', 'uLookLutIntensity', 'uLookLutSize', 'uLookDomainMin', 'uLookDomainMax',
    ];
    for (const name of names) {
      this.uniforms[name] = gl.getUniformLocation(program, name);
    }

    this.videoTex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_2D, this.videoTex);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);

    this.clipLutTex = this._createIdentityLut3D(gl);
    this.lookLutTex = this._createIdentityLut3D(gl);
    this.webgl2Available = true;
  }

  _createIdentityLut3D(gl) {
    const tex = gl.createTexture();
    gl.bindTexture(gl.TEXTURE_3D, tex);
    gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_WRAP_R, gl.CLAMP_TO_EDGE);
    gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
    gl.texParameteri(gl.TEXTURE_3D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
    const id2 = new Uint8Array([
      0, 0, 0, 255, 255, 0, 0, 255,
      0, 255, 0, 255, 255, 255, 0, 255,
      0, 0, 255, 255, 255, 0, 255, 255,
      0, 255, 255, 255, 255, 255, 255, 255,
    ]);
    gl.texImage3D(gl.TEXTURE_3D, 0, gl.RGBA8, 2, 2, 2, 0, gl.RGBA, gl.UNSIGNED_BYTE, id2);
    return tex;
  }

  _uploadLut3D(tex, lut) {
    const gl = this.gl;
    if (!gl || !lut) return;
    gl.bindTexture(gl.TEXTURE_3D, tex);
    if (lut.kind === '3D') {
      const s = lut.size;
      gl.texImage3D(gl.TEXTURE_3D, 0, gl.RGBA8, s, s, s, 0, gl.RGBA, gl.UNSIGNED_BYTE, lut.dataRgba8);
    } else {
      // Promote 1D LUT into a compact 33^3 3D LUT so the shader path stays unified
      const n = 33;
      const src = lut.dataFloat;
      const srcN = lut.size;
      const cube = new Uint8Array(n * n * n * 4);
      const sample1d = (v, ch) => {
        const pos = clamp(v, 0, 1) * (srcN - 1);
        const i0 = Math.floor(pos);
        const i1 = Math.min(i0 + 1, srcN - 1);
        const f = pos - i0;
        return src[i0 * 3 + ch] + (src[i1 * 3 + ch] - src[i0 * 3 + ch]) * f;
      };
      let off = 0;
      for (let b = 0; b < n; b += 1) {
        const bv = sample1d(b / (n - 1), 2);
        for (let g = 0; g < n; g += 1) {
          const gv = sample1d(g / (n - 1), 1);
          for (let r = 0; r < n; r += 1) {
            const rv = sample1d(r / (n - 1), 0);
            cube[off] = Math.round(clamp(rv, 0, 1) * 255);
            cube[off + 1] = Math.round(clamp(gv, 0, 1) * 255);
            cube[off + 2] = Math.round(clamp(bv, 0, 1) * 255);
            cube[off + 3] = 255;
            off += 4;
          }
        }
      }
      gl.texImage3D(gl.TEXTURE_3D, 0, gl.RGBA8, n, n, n, 0, gl.RGBA, gl.UNSIGNED_BYTE, cube);
    }
  }

  renderFrame(videoEl, { grade = null, clipLut = null, lookLut = null, lookLutIntensity = 1 } = {}) {
    if (!this.webgl2Available || !this.gl || !videoEl) return false;
    if (typeof this.gl.isContextLost === 'function' && this.gl.isContextLost()) {
      this.webgl2Available = false;
      return false;
    }
    const vw = Number(videoEl.videoWidth || videoEl.width || 0);
    const vh = Number(videoEl.videoHeight || videoEl.height || 0);
    if (vw <= 0 || vh <= 0) return false;
    if (videoEl.readyState != null && videoEl.readyState < 2) return false;

    const gl = this.gl;
    if (this.canvas.width !== vw || this.canvas.height !== vh) {
      this.canvas.width = vw;
      this.canvas.height = vh;
    }

    const norm = normalizeColorGrade(grade);
    const hasPrimary = hasPrimaryGradeAdjustments(norm) ? 1 : 0;
    const hasClipLut = (clipLut && norm && norm.enabled !== false && norm.lut_intensity > GRADE_EPS) ? 1 : 0;
    const hasLookLut = (lookLut && lookLutIntensity > GRADE_EPS) ? 1 : 0;

    if (hasClipLut && this.clipLutKey !== clipLut) {
      this._uploadLut3D(this.clipLutTex, clipLut);
      this.clipLutKey = clipLut;
    }
    if (hasLookLut && this.lookLutKey !== lookLut) {
      this._uploadLut3D(this.lookLutTex, lookLut);
      this.lookLutKey = lookLut;
    }

    gl.viewport(0, 0, vw, vh);
    gl.useProgram(this.program);

    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, this.videoTex);
    try {
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, videoEl);
    } catch {
      return false;
    }
    gl.uniform1i(this.uniforms.uVideo, 0);

    gl.activeTexture(gl.TEXTURE1);
    gl.bindTexture(gl.TEXTURE_3D, this.clipLutTex);
    gl.uniform1i(this.uniforms.uClipLut, 1);

    gl.activeTexture(gl.TEXTURE2);
    gl.bindTexture(gl.TEXTURE_3D, this.lookLutTex);
    gl.uniform1i(this.uniforms.uLookLut, 2);

    const g = norm ?? DEFAULT_COLOR_GRADE;
    gl.uniform1i(this.uniforms.uHasPrimary, hasPrimary);
    gl.uniform1f(this.uniforms.uExposure, g.exposure);
    gl.uniform1f(this.uniforms.uContrast, g.contrast);
    gl.uniform1f(this.uniforms.uSaturation, g.saturation);
    gl.uniform1f(this.uniforms.uTemperature, g.temperature);
    gl.uniform1f(this.uniforms.uTint, g.tint);
    gl.uniform3fv(this.uniforms.uLift, g.lift);
    gl.uniform3fv(this.uniforms.uGamma, g.gamma);
    gl.uniform3fv(this.uniforms.uGain, g.gain);

    gl.uniform1i(this.uniforms.uHasClipLut, hasClipLut);
    gl.uniform1f(this.uniforms.uClipLutIntensity, hasClipLut ? g.lut_intensity : 0);
    gl.uniform1f(this.uniforms.uClipLutSize, hasClipLut ? (clipLut.kind === '3D' ? clipLut.size : 33) : 2);
    gl.uniform3fv(this.uniforms.uClipDomainMin, hasClipLut ? clipLut.domainMin : [0, 0, 0]);
    gl.uniform3fv(this.uniforms.uClipDomainMax, hasClipLut ? clipLut.domainMax : [1, 1, 1]);

    gl.uniform1i(this.uniforms.uHasLookLut, hasLookLut);
    gl.uniform1f(this.uniforms.uLookLutIntensity, hasLookLut ? lookLutIntensity : 0);
    gl.uniform1f(this.uniforms.uLookLutSize, hasLookLut ? (lookLut.kind === '3D' ? lookLut.size : 33) : 2);
    gl.uniform3fv(this.uniforms.uLookDomainMin, hasLookLut ? lookLut.domainMin : [0, 0, 0]);
    gl.uniform3fv(this.uniforms.uLookDomainMax, hasLookLut ? lookLut.domainMax : [1, 1, 1]);

    gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
    return true;
  }

  destroy() {
    if (this.canvas && typeof this.canvas.removeEventListener === 'function') {
      this.canvas.removeEventListener('webglcontextlost', this._handleContextLost, false);
      this.canvas.removeEventListener('webglcontextrestored', this._handleContextRestored, false);
    }
    if (this.gl) {
      if (this.videoTex) this.gl.deleteTexture(this.videoTex);
      if (this.clipLutTex) this.gl.deleteTexture(this.clipLutTex);
      if (this.lookLutTex) this.gl.deleteTexture(this.lookLutTex);
      if (this.program) this.gl.deleteProgram(this.program);
    }
    this.videoTex = null;
    this.clipLutTex = null;
    this.lookLutTex = null;
    this.program = null;
    this.clipLutKey = null;
    this.lookLutKey = null;
    this.gl = null;
    this.webgl2Available = false;
  }
}

// ---------------------------------------------------------------------------
// Shared .cube LUT cache & color-grade controller for SequencePlayer & ComparePlayer
// ---------------------------------------------------------------------------

export const LUT_RETRY_COOLDOWN_MS = 5000;
export const WEBGL2_FALLBACK_WARNING =
  'WebGL2 unavailable: using CSS filter fallback (3D LUTs are inactive and scopes show ungraded video).';

export class CubeLutCache {
  constructor({ fetchImpl = null, retryCooldownMs = LUT_RETRY_COOLDOWN_MS, now = () => Date.now() } = {}) {
    this._fetchImpl = typeof fetchImpl === 'function'
      ? fetchImpl
      : (typeof fetch === 'function' ? fetch.bind(globalThis) : null);
    this._retryCooldownMs = Math.max(0, Number(retryCooldownMs) || 0);
    this._now = typeof now === 'function' ? now : () => Date.now();
    this._cache = new Map();
    this._inFlight = new Map();
    this._failedAt = new Map();
    this._errors = new Map();
    this._listeners = new Set();
  }

  subscribe(listener) {
    if (typeof listener !== 'function') return () => {};
    this._listeners.add(listener);
    return () => { this._listeners.delete(listener); };
  }

  _emit(event) {
    for (const listener of Array.from(this._listeners)) {
      try { listener(event); } catch {}
    }
  }

  get(lutName) {
    const valid = validateLutName(lutName);
    if (!valid) return null;
    const entry = this._cache.get(valid);
    return entry && entry !== 'loading' ? entry : null;
  }

  has(lutName) {
    const valid = validateLutName(lutName);
    return Boolean(valid && this._cache.has(valid));
  }

  getError(lutName) {
    const valid = validateLutName(lutName);
    return valid ? (this._errors.get(valid) ?? null) : null;
  }

  setParsed(lutName, parsedLut) {
    if (!lutName) return;
    const key = validateLutName(lutName) ?? String(lutName);
    this._failedAt.delete(key);
    this._errors.delete(key);
    this._inFlight.delete(key);
    if (parsedLut) {
      this._cache.set(key, parsedLut);
      this._emit({ type: 'lut-loaded', lutName: key, lut: parsedLut });
    } else {
      this._cache.delete(key);
      this._emit({ type: 'lut-cleared', lutName: key });
    }
  }

  invalidate() {
    this._cache.clear();
    this._inFlight.clear();
    this._failedAt.clear();
    this._errors.clear();
    this._emit({ type: 'lut-cache-invalidated' });
  }

  clear() {
    this.invalidate();
  }

  ensureLoaded(lutName, { force = false, fetchImpl = null } = {}) {
    const valid = validateLutName(lutName);
    if (!valid) return null;
    const existing = this._cache.get(valid);
    if (existing && existing !== 'loading') return Promise.resolve(existing);
    if (this._inFlight.has(valid)) return this._inFlight.get(valid);

    const fetchFn = typeof fetchImpl === 'function' ? fetchImpl : this._fetchImpl;
    if (!fetchFn) return null;

    if (!force) {
      const failedAt = this._failedAt.get(valid);
      if (failedAt != null && (this._now() - failedAt) < this._retryCooldownMs) {
        return null;
      }
    }

    this._failedAt.delete(valid);
    this._cache.set(valid, 'loading');
    const url = `/h3c/api/v1/luts/${encodeURIComponent(valid)}`;

    const recordError = (code, message, extra = {}) => {
      if (this._cache.get(valid) === 'loading') this._cache.delete(valid);
      this._inFlight.delete(valid);
      this._failedAt.set(valid, this._now());
      const errObj = { type: 'lut-error', lutName: valid, code, message, ...extra };
      this._errors.set(valid, errObj);
      this._emit(errObj);
      return null;
    };

    const promise = Promise.resolve()
      .then(() => fetchFn(url))
      .then((res) => {
        if (!res) {
          return recordError('network', `Failed to load LUT "${valid}": no response from server.`);
        }
        if (!res.ok) {
          const status = Number(res.status) || 0;
          const statusText = status ? `HTTP ${status}` : 'request failed';
          return recordError('http', `Failed to load LUT "${valid}" (${statusText}).`, { status });
        }
        return Promise.resolve(res.text()).then((text) => {
          if (!this._inFlight.has(valid)) return null;
          if (!text || !String(text).trim()) {
            return recordError('empty', `Failed to load LUT "${valid}": file is empty.`);
          }
          try {
            const parsed = parseCubeLut(text, { name: valid });
            this._inFlight.delete(valid);
            this._failedAt.delete(valid);
            this._errors.delete(valid);
            this._cache.set(valid, parsed);
            this._emit({ type: 'lut-loaded', lutName: valid, lut: parsed });
            return parsed;
          } catch (err) {
            const detail = String(err?.message || 'invalid .cube format');
            return recordError('parse', `Failed to parse LUT "${valid}": ${detail}.`);
          }
        });
      })
      .catch((err) => {
        if (!this._inFlight.has(valid)) return null;
        const detail = String(err?.message || 'network error');
        return recordError('network', `Failed to load LUT "${valid}": ${detail}.`);
      });

    this._inFlight.set(valid, promise);
    return promise;
  }
}

export class ColorGradeController {
  constructor({
    lutCache = null,
    fetchImpl = null,
    retryCooldownMs = LUT_RETRY_COOLDOWN_MS,
    onRenderRequest = null,
    onStatusChange = null,
  } = {}) {
    this._ownsLutCache = !lutCache;
    this.lutCache = lutCache ?? new CubeLutCache({ fetchImpl, retryCooldownMs });
    this._fetchImpl = typeof fetchImpl === 'function' ? fetchImpl : null;
    this._onRenderRequest = typeof onRenderRequest === 'function' ? onRenderRequest : null;
    this._onStatusChange = typeof onStatusChange === 'function' ? onStatusChange : null;
    this._gradeOverrides = new Map();
    this._lookLutOverride = undefined;
    this._bypass = false;
    this._panes = new Map();
    this._destroyed = false;
    this._lastStatusKey = '';
    this._status = Object.freeze({
      fallbackActive: false,
      lutErrors: Object.freeze([]),
      warnings: Object.freeze([]),
      message: '',
    });

    this._unsubscribeLut = this.lutCache.subscribe((event) => {
      if (this._destroyed) return;
      if (event?.type === 'lut-cache-invalidated') {
        for (const pane of this._panes.values()) {
          pane.renderer?.invalidateLuts?.();
        }
      }
      this._onRenderRequest?.(event);
    });
  }

  mountPane(id, canvas) {
    if (this._destroyed || !id || !canvas) return null;
    if (this._panes.has(id)) {
      this._panes.get(id)?.renderer?.destroy?.();
      this._panes.delete(id);
    }
    const renderer = new WebGL2ColorGradeRenderer(canvas, {
      onContextLost: () => {
        if (!this._destroyed) this._onRenderRequest?.({ type: 'webgl-context-lost', paneId: id });
      },
      onContextRestored: () => {
        if (!this._destroyed) this._onRenderRequest?.({ type: 'webgl-context-restored', paneId: id });
      },
    });
    const entry = { id, canvas, renderer };
    this._panes.set(id, entry);
    return entry;
  }

  getPane(id) {
    return this._panes.get(id) ?? null;
  }

  get webgl2Available() {
    for (const pane of this._panes.values()) {
      if (pane.renderer?.webgl2Available) return true;
    }
    return false;
  }

  get status() {
    return this._status;
  }

  get bypass() {
    return this._bypass;
  }

  setBypass(bypass) {
    if (this._destroyed) return;
    this._bypass = Boolean(bypass);
  }

  setSegmentGrade(boxId, grade) {
    if (!boxId || this._destroyed) return;
    if (grade == null) {
      this._gradeOverrides.delete(boxId);
      return;
    }
    const norm = normalizeColorGrade(grade);
    if (!norm) {
      this._gradeOverrides.delete(boxId);
    } else {
      this._gradeOverrides.set(boxId, norm);
      if (norm.lut_name) this.ensureLutLoaded(norm.lut_name);
    }
  }

  setLookLut(lookLut) {
    if (this._destroyed) return;
    this._lookLutOverride = lookLut === undefined ? undefined : normalizeLookLut(lookLut);
    if (this._lookLutOverride?.lut_name) {
      this.ensureLutLoaded(this._lookLutOverride.lut_name);
    }
  }

  clearOverrides() {
    if (this._destroyed) return;
    this._gradeOverrides.clear();
    this._lookLutOverride = undefined;
  }

  invalidateLutCache() {
    if (this._destroyed) return;
    for (const pane of this._panes.values()) {
      pane.renderer?.invalidateLuts?.();
    }
    this.lutCache.invalidate();
  }

  setParsedLut(lutName, parsedLut) {
    if (!lutName || this._destroyed) return;
    this.lutCache.setParsed(lutName, parsedLut);
  }

  ensureLutLoaded(lutName, opts = {}) {
    if (!lutName || this._destroyed) return null;
    return this.lutCache.ensureLoaded(lutName, { fetchImpl: this._fetchImpl, ...opts });
  }

  resolveGrade(boxId, baseGrade = null) {
    if (boxId && this._gradeOverrides.has(boxId)) {
      return this._gradeOverrides.get(boxId);
    }
    return baseGrade ?? null;
  }

  resolveLookLut(baseLookLut = null) {
    return this._lookLutOverride !== undefined ? this._lookLutOverride : (baseLookLut ?? null);
  }

  getActiveCanvas(paneId) {
    const pane = this._panes.get(paneId);
    if (!pane?.canvas) return null;
    if (pane.canvas.hidden) return null;
    if (!(Number(pane.canvas.width) > 0 && Number(pane.canvas.height) > 0)) return null;
    return pane.canvas;
  }

  renderPane(paneId, videoEl, { grade = null, lookLut = null, standbyVideos = [] } = {}) {
    const pane = this._panes.get(paneId);
    for (const standby of standbyVideos) {
      if (standby?.style) standby.style.filter = '';
    }
    if (!pane?.canvas) {
      return { active: false, usedWebgl2: false, fallbackActive: false, lutErrors: [] };
    }

    const gradeActive = isColorGradeActive(grade);
    const lookActive = isLookLutActive(lookLut);

    if (this._bypass || !videoEl || (!gradeActive && !lookActive)) {
      pane.canvas.hidden = true;
      if (videoEl?.style) videoEl.style.filter = '';
      return { active: false, usedWebgl2: false, fallbackActive: false, lutErrors: [] };
    }

    const clipLutName = gradeActive ? validateLutName(grade?.lut_name) : null;
    const lookLutName = lookActive ? validateLutName(lookLut?.lut_name) : null;
    if (clipLutName) this.ensureLutLoaded(clipLutName);
    if (lookLutName) this.ensureLutLoaded(lookLutName);

    const lutErrors = [];
    const seenErrorLuts = new Set();
    for (const name of [clipLutName, lookLutName]) {
      if (!name || seenErrorLuts.has(name)) continue;
      const err = this.lutCache.getError(name);
      if (err) {
        seenErrorLuts.add(name);
        lutErrors.push(err);
      }
    }

    const clipLut = clipLutName ? this.lutCache.get(clipLutName) : null;
    const lookLutParsed = lookLutName ? this.lutCache.get(lookLutName) : null;

    if (pane.renderer?.webgl2Available) {
      const rendered = pane.renderer.renderFrame(videoEl, {
        grade: gradeActive ? grade : null,
        clipLut,
        lookLut: lookLutParsed,
        lookLutIntensity: lookActive ? Number(lookLut.lut_intensity ?? 1) : 0,
      });
      if (rendered) {
        pane.canvas.hidden = false;
        if (videoEl.style) videoEl.style.filter = '';
        return { active: true, usedWebgl2: true, fallbackActive: false, lutErrors };
      }
    }

    pane.canvas.hidden = true;
    const cssFilter = gradeActive ? buildCssFilterFallback(grade) : '';
    if (videoEl.style) {
      videoEl.style.filter = cssFilter;
    }
    const fallbackActive = !pane.renderer?.webgl2Available;
    return { active: true, usedWebgl2: false, fallbackActive, lutErrors };
  }

  updateStatus(paneResults = []) {
    let fallbackActive = false;
    const lutErrors = [];
    const seenErrorLuts = new Set();

    for (const res of paneResults) {
      if (!res) continue;
      if (res.fallbackActive) fallbackActive = true;
      for (const err of (res.lutErrors ?? [])) {
        if (!err?.lutName || seenErrorLuts.has(err.lutName)) continue;
        seenErrorLuts.add(err.lutName);
        lutErrors.push({ ...err });
      }
    }

    const warnings = [];
    for (const err of lutErrors) {
      warnings.push({
        kind: 'lut-error',
        lutName: err.lutName,
        code: err.code,
        message: err.message,
      });
    }
    if (fallbackActive) {
      warnings.push({
        kind: 'webgl2-fallback',
        code: 'webgl2-unavailable',
        message: WEBGL2_FALLBACK_WARNING,
      });
    }

    const message = warnings.map((w) => w.message).join(' ');
    const key = JSON.stringify([fallbackActive, warnings.map((w) => [w.kind, w.lutName ?? '', w.code ?? '', w.message])]);
    if (key !== this._lastStatusKey) {
      this._lastStatusKey = key;
      this._status = Object.freeze({
        fallbackActive,
        lutErrors: Object.freeze(lutErrors),
        warnings: Object.freeze(warnings),
        message,
      });
      this._onStatusChange?.(this._status);
    }
    return this._status;
  }

  destroy() {
    if (this._destroyed) return;
    this._destroyed = true;
    this._unsubscribeLut?.();
    this._unsubscribeLut = null;
    for (const pane of this._panes.values()) {
      pane.renderer?.destroy?.();
    }
    this._panes.clear();
    this._gradeOverrides.clear();
    this._lookLutOverride = undefined;
    if (this._ownsLutCache) {
      this.lutCache.clear();
    }
  }
}
