// ---------------------------------------------------------------------------
// CompanionMannequin — skeletal-animation R3F character rig
//
// Accepts animation-intent tokens from the VisualManifest interpreter,
// crossfades between skeletal animation states over a 300 ms window, and
// drives visor/eye-glow emissive intensity from the backend's vibe.energy.
//
// When no external animation clips are supplied, the component generates
// synthetic procedural clips so the system is immediately testable.
// Swap in real GLTF-loaded clips via the `animationClips` prop once the
// asset pipeline is wired.
// ---------------------------------------------------------------------------

import { useEffect, useRef, useMemo } from 'react';
import { useFrame } from '@react-three/fiber';
import * as THREE from 'three';
import type { ColorVector } from '../../core/use-visual-intent';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const CROSSFADE_DURATION = 0.3;
const CLIP_DURATION = 2;
const VISOR_EMISSIVE_MIN = 0.05;
const VISOR_EMISSIVE_MAX = 1.2;

const INTENT_TO_CLIP: Record<string, string> = {
  AMBIENT_REST:        'idle_ambient',
  AIR_WRITING:         'air_writing',
  PANIC_REPAIR:        'panic_repair',
  WALK_TO_TERMINAL:    'walk_to_terminal',
  ANALYZE_HOLOGRAM:    'analyze_hologram',
  GENERIC_PROCESSING:  'generic_processing',
  STANDBY:             'standby',
};

const SYNTHETIC_CLIP_NAMES = new Set(Object.values(INTENT_TO_CLIP));

// ---------------------------------------------------------------------------
// Props
// ---------------------------------------------------------------------------

export interface CompanionMannequinProps {
  /** Primary intent token (index 0); fallback tokens ignored for now. */
  animationIntent: string[];
  /** Colour vector driving the visor/eye-glow emissive tint. */
  color: ColorVector;
  /** Normalised [0, 1] — maps directly to visor emissive intensity. */
  energy: number;
  /** Body material colour override (e.g. from appearance preset). */
  bodyColor?: string;
  /** Accent/trim colour override (collar, hand tips). */
  accentColor?: string;
  /**
   * Optional pre-loaded animation clips keyed by intent token
   * (e.g. "AMBIENT_REST", "AIR_WRITING", …). When provided, these
   * replace the synthetic placeholder clips.
   */
  animationClips?: Record<string, THREE.AnimationClip>;
}

// ---------------------------------------------------------------------------
// Synthetic clip factory  —  placeholders for the unloaded-asset phase
// ---------------------------------------------------------------------------

function buildSyntheticClips(
  root: THREE.Object3D,
): Map<string, THREE.AnimationClip> {
  const clips = new Map<string, THREE.AnimationClip>();
  const tracks: Record<string, THREE.VectorKeyframeTrack[]> = {
    idle_ambient:        _idleTracks(root),
    air_writing:         _airWriteTracks(root),
    panic_repair:        _panicTracks(root),
    walk_to_terminal:    _walkTracks(root),
    analyze_hologram:    _hologramTracks(root),
    generic_processing:  _genericTracks(root),
    standby:             _standbyTracks(root),
  };

  for (const [name, keyframes] of Object.entries(tracks)) {
    clips.set(name, new THREE.AnimationClip(name, CLIP_DURATION, keyframes));
  }
  return clips;
}

/** Locate a child by name under the mannequin root. */
function _child(root: THREE.Object3D, name: string): THREE.Object3D {
  const found = root.getObjectByName(name);
  if (!found) throw new Error(`CompanionMannequin: missing child "${name}"`);
  return found;
}

/** Sine-based position track at a given frequency. */
function _posTrack(
  target: THREE.Object3D,
  axis: 'x' | 'y' | 'z',
  freq: number,
  amp: number,
  offset = 0,
): THREE.VectorKeyframeTrack {
  const times: number[] = [];
  const values: number[] = [];
  const steps = 30;
  for (let i = 0; i <= steps; i++) {
    const t = (i / steps) * CLIP_DURATION;
    times.push(t);
    const base = target.position[axis];
    values.push(base + Math.sin(t * freq * Math.PI * 2 + offset) * amp);
  }
  const prop = `.position[${axis}]`;
  return new THREE.VectorKeyframeTrack(target.name + prop, times, values);
}

function _rotTrack(
  target: THREE.Object3D,
  axis: 'x' | 'y' | 'z',
  freq: number,
  amp: number,
  offset = 0,
): THREE.VectorKeyframeTrack {
  const times: number[] = [];
  const values: number[] = [];
  const steps = 30;
  for (let i = 0; i <= steps; i++) {
    const t = (i / steps) * CLIP_DURATION;
    times.push(t);
    const base = target.rotation[axis];
    values.push(base + Math.sin(t * freq * Math.PI * 2 + offset) * amp);
  }
  const prop = `.rotation[${axis}]`;
  return new THREE.VectorKeyframeTrack(target.name + prop, times, values);
}

function _idleTracks(root: THREE.Object3D): THREE.VectorKeyframeTrack[] {
  // Slow breathing + gentle head sway
  const grp = _child(root, 'MannequinRoot');
  return [
    _posTrack(_child(root, 'Torso'), 'y', 0.4, 0.015),
    _rotTrack(_child(root, 'Head'), 'y', 0.15, 0.04),
    _posTrack(grp, 'y', 0.3, 0.005),
  ];
}

function _airWriteTracks(root: THREE.Object3D): THREE.VectorKeyframeTrack[] {
  return [
    _rotTrack(_child(root, 'LeftArm'), 'x', 0.8, 0.4),
    _rotTrack(_child(root, 'LeftArm'), 'z', 0.6, 0.25),
    _rotTrack(_child(root, 'RightArm'), 'x', 0.7, 0.35, 1.2),
    _rotTrack(_child(root, 'RightArm'), 'z', 0.5, 0.2, 0.8),
    _rotTrack(_child(root, 'Head'), 'y', 0.3, 0.06),
  ];
}

function _panicTracks(root: THREE.Object3D): THREE.VectorKeyframeTrack[] {
  return [
    _rotTrack(_child(root, 'LeftArm'), 'x', 1.8, 0.5),
    _rotTrack(_child(root, 'LeftArm'), 'z', 2.2, 0.3),
    _rotTrack(_child(root, 'RightArm'), 'x', 2.0, 0.45),
    _rotTrack(_child(root, 'RightArm'), 'z', 2.4, 0.25),
    _rotTrack(_child(root, 'Head'), 'x', 1.5, 0.08),
    _posTrack(_child(root, 'Torso'), 'y', 2.5, 0.02),
  ];
}

function _walkTracks(root: THREE.Object3D): THREE.VectorKeyframeTrack[] {
  return [
    _rotTrack(_child(root, 'LeftArm'), 'z', 0.9, 0.25),
    _rotTrack(_child(root, 'RightArm'), 'z', 0.9, 0.25, 1.0),
    _rotTrack(_child(root, 'Head'), 'y', 0.3, 0.05),
    _posTrack(_child(root, 'Torso'), 'y', 0.8, 0.01),
  ];
}

function _hologramTracks(root: THREE.Object3D): THREE.VectorKeyframeTrack[] {
  return [
    _rotTrack(_child(root, 'Head'), 'x', 0.2, 0.1, 0.5),
    _rotTrack(_child(root, 'Head'), 'y', 0.1, 0.03),
    _rotTrack(_child(root, 'RightArm'), 'z', 0.3, 0.08),
  ];
}

function _genericTracks(root: THREE.Object3D): THREE.VectorKeyframeTrack[] {
  return [
    _rotTrack(_child(root, 'Head'), 'y', 0.25, 0.05),
    _posTrack(_child(root, 'Torso'), 'y', 0.5, 0.012),
  ];
}

function _standbyTracks(_root: THREE.Object3D): THREE.VectorKeyframeTrack[] {
  return []; // frozen pose — no tracks
}

// ---------------------------------------------------------------------------
// Sub-components  —  procedural mannequin parts
// ---------------------------------------------------------------------------

/** Low-poly stylised head with a flat visor panel. */
function Head({ color, bodyColor }: { color: THREE.Color; bodyColor?: string }) {
  return (
    <group name="Head" position={[0, 1.85, 0]}>
      {/* Cranium */}
      <mesh position={[0, 0.08, 0]}>
        <icosahedronGeometry args={[0.28, 1]} />
        <meshPhysicalMaterial
          color={bodyColor ?? '#1a1a2e'}
          metalness={0.6}
          roughness={0.4}
        />
      </mesh>
      {/* Visor / eye-glow panel */}
      <mesh position={[0, 0.03, 0.26]} rotation={[0.05, 0, 0]}>
        <boxGeometry args={[0.35, 0.08, 0.02]} />
        <meshPhysicalMaterial
          color={color}
          emissive={color}
          emissiveIntensity={VISOR_EMISSIVE_MIN}
          transparent
          opacity={0.9}
          metalness={0.2}
          roughness={0.1}
        />
      </mesh>
    </group>
  );
}

function Torso({ bodyColor, accentColor }: { bodyColor?: string; accentColor?: string }) {
  return (
    <group name="Torso" position={[0, 1.2, 0]}>
      {/* Main body — capsule-like with rounded ends */}
      <mesh position={[0, 0.35, 0]}>
        <cylinderGeometry args={[0.35, 0.5, 0.6, 10]} />
        <meshPhysicalMaterial
          color={bodyColor ?? '#12122a'}
          metalness={0.7}
          roughness={0.3}
        />
      </mesh>
      {/* Collar / shoulder ring */}
      <mesh position={[0, 0.62, 0]}>
        <torusGeometry args={[0.4, 0.03, 8, 24]} />
        <meshPhysicalMaterial
          color={accentColor ?? '#00d4ff'}
          metalness={0.9}
          roughness={0.2}
          emissive={accentColor ?? '#00d4ff'}
          emissiveIntensity={0.1}
        />
      </mesh>
    </group>
  );
}

function LeftArm({ bodyColor, accentColor }: { bodyColor?: string; accentColor?: string }) {
  return (
    <group name="LeftArm" position={[-0.5, 1.35, 0]}>
      <mesh position={[0, -0.35, 0]}>
        <cylinderGeometry args={[0.08, 0.09, 0.6, 8]} />
        <meshPhysicalMaterial
          color={bodyColor ?? '#12122a'}
          metalness={0.7}
          roughness={0.3}
        />
      </mesh>
      {/* Hand / manipulator tip */}
      <mesh position={[0, -0.65, 0]}>
        <icosahedronGeometry args={[0.06, 0]} />
        <meshPhysicalMaterial
          color={accentColor ?? '#00d4ff'}
          emissive={accentColor ?? '#00d4ff'}
          emissiveIntensity={0.15}
          metalness={0.5}
          roughness={0.3}
        />
      </mesh>
    </group>
  );
}

function RightArm({ bodyColor, accentColor }: { bodyColor?: string; accentColor?: string }) {
  return (
    <group name="RightArm" position={[0.5, 1.35, 0]}>
      <mesh position={[0, -0.35, 0]}>
        <cylinderGeometry args={[0.08, 0.09, 0.6, 8]} />
        <meshPhysicalMaterial
          color={bodyColor ?? '#12122a'}
          metalness={0.7}
          roughness={0.3}
        />
      </mesh>
      <mesh position={[0, -0.65, 0]}>
        <icosahedronGeometry args={[0.06, 0]} />
        <meshPhysicalMaterial
          color={accentColor ?? '#00d4ff'}
          emissive={accentColor ?? '#00d4ff'}
          emissiveIntensity={0.15}
          metalness={0.5}
          roughness={0.3}
        />
      </mesh>
    </group>
  );
}

// ---------------------------------------------------------------------------
// Main component
// ---------------------------------------------------------------------------

export default function CompanionMannequin({
  animationIntent,
  color,
  energy,
  bodyColor,
  accentColor,
  animationClips,
}: CompanionMannequinProps) {
  // --------------------------------------------------
  // Refs
  // --------------------------------------------------

  const rootRef = useRef<THREE.Group>(null);
  const mixerRef = useRef<THREE.AnimationMixer | null>(null);
  const visorRef = useRef<THREE.Mesh>(null);
  const actionsRef = useRef<Map<string, THREE.AnimationAction>>(new Map());
  const currentClipRef = useRef<string | null>(null);

  // --------------------------------------------------
  // Colour — cached THREE.Color to avoid allocation per frame
  // --------------------------------------------------

  const color3 = useMemo(() => new THREE.Color(color.r, color.g, color.b), [color.r, color.g, color.b]);

  // --------------------------------------------------
  // Mixer initialisation  (runs once on mount)
  // --------------------------------------------------

  useEffect(() => {
    const root = rootRef.current;
    if (!root) return;

    const mixer = new THREE.AnimationMixer(root);
    mixerRef.current = mixer;

    // Collect clips into a uniform map.
    const clipMap: Map<string, THREE.AnimationClip> =
      animationClips
        ? new Map(Object.entries(animationClips))
        : buildSyntheticClips(root);

    // Build actions for every recognised intent.
    const intentNames = animationClips
      ? Object.keys(animationClips)
      : Object.values(INTENT_TO_CLIP);

    for (const clipName of intentNames) {
      const clip = clipMap.get(clipName);
      if (!clip) continue;
      const action = mixer.clipAction(clip);
      action.setLoop(THREE.LoopRepeat, Infinity);
      action.play();
      actionsRef.current.set(clipName, action);
    }

    // Default: fade to idle.
    const idleAction = actionsRef.current.get('idle_ambient');
    if (idleAction) {
      idleAction.setEffectiveWeight(1);
      currentClipRef.current = 'idle_ambient';
    }

    // --------------------------------------------------
    // Cleanup  — unbind, stop, flush
    // --------------------------------------------------

    return () => {
      mixer.stopAllAction();
      for (const action of actionsRef.current.values()) {
        action.stop();
      }
      actionsRef.current.clear();
      mixer.uncacheRoot(root);
      mixerRef.current = null;
      currentClipRef.current = null;
    };
    // animationClips is intentionally excluded: changing clips mid-lifecycle
    // is not supported. Supply them from the start or rely on synthetic clips.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // --------------------------------------------------
  // Crossfade on intent change
  // --------------------------------------------------

  const prevIntentRef = useRef<string | null>(null);

  useEffect(() => {
    const token = animationIntent[0];
    if (!token) return;

    const clipName = INTENT_TO_CLIP[token] ?? 'standby';
    if (clipName === currentClipRef.current) return;

    const next = actionsRef.current.get(clipName);
    const prev = currentClipRef.current
      ? actionsRef.current.get(currentClipRef.current)
      : null;

    if (!next) return;

    next.reset();
    next.setEffectiveTimeScale(1);
    next.setEffectiveWeight(1);
    next.play();

    if (prev && prev !== next) {
      prev.crossFadeTo(next, CROSSFADE_DURATION, false);
    } else {
      next.setEffectiveWeight(1);
    }

    currentClipRef.current = clipName;
    prevIntentRef.current = token;
  }, [animationIntent]);

  // --------------------------------------------------
  // Per-frame: tick mixer & update visor emissive
  // --------------------------------------------------

  useFrame((_state, delta) => {
    const mixer = mixerRef.current;
    if (mixer) {
      mixer.update(delta);
    }

    const visor = visorRef.current;
    if (visor) {
      const mat = visor.material as THREE.MeshPhysicalMaterial;
      mat.emissiveIntensity = VISOR_EMISSIVE_MIN + energy * (VISOR_EMISSIVE_MAX - VISOR_EMISSIVE_MIN);
      mat.color.copy(color3);
      mat.emissive.copy(color3);
    }
  });

  // --------------------------------------------------
  // Render
  // --------------------------------------------------

  return (
    <group ref={rootRef} name="MannequinRoot" position={[0, -0.5, 0]}>
      <Torso bodyColor={bodyColor} accentColor={accentColor} />
      <LeftArm bodyColor={bodyColor} accentColor={accentColor} />
      <RightArm bodyColor={bodyColor} accentColor={accentColor} />
      <Head color={color3} bodyColor={bodyColor} />
    </group>
  );
}
