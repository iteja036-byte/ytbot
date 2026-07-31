// ---------------------------------------------------------------------------
// AmbientWorkspace — real-time reactive R3F scene lighting and environment
//
// Consumes the VisualManifest produced by useVisualIntent + raw presence
// telemetry to drive a living 3D workspace with smooth interpolation.
//
// Must be placed inside a parent <Canvas> element (see App.tsx).
// ---------------------------------------------------------------------------

import { useRef } from 'react';
import { useFrame } from '@react-three/fiber';
import * as THREE from 'three';
import { lerp } from '../../lib/utils';
import type { VisualManifest } from '../../core/use-visual-intent';
import type { PresenceData } from '../../core/use-presence';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const NEUTRAL: { r: number; g: number; b: number; blinkHz: number } = { r: 0.15, g: 0.15, b: 0.25, blinkHz: 0 };
const LERP_LIGHT_COLOR = 0.8;
const LERP_LIGHT_INTENSITY = 0.6;
const LERP_POINT_DISTANCE = 0.4;

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export default function AmbientWorkspace({
  manifest,
  presence,
}: {
  manifest: VisualManifest | null;
  presence: PresenceData | null;
}) {
  // --------------------------------------------------
  // Refs — Three.js objects mutated imperatively
  // --------------------------------------------------

  const ambientRef = useRef<THREE.AmbientLight>(null);
  const dirRef = useRef<THREE.DirectionalLight>(null);
  const pointRef = useRef<THREE.PointLight>(null);

  const tableSurfaceRef = useRef<THREE.Mesh>(null);
  const ringRef = useRef<THREE.Mesh>(null);
  const beamRef = useRef<THREE.Mesh>(null);

  // Persistent animated values (not state — no re-renders).
  const anim = useRef({
    ambientIntensity: 0.2,
    dirIntensity: 0.5,
    pointIntensity: 1.0,
    pointDistance: 5,
    ringOpacity: 0.4,
    beamOpacity: 0.2,
  });

  // --------------------------------------------------
  // Animation loop
  // --------------------------------------------------

  useFrame((state, delta) => {
    const t = state.clock.elapsedTime;

    // -- resolve target colour ---------------------------------------------

    const cv = manifest?.color;
    const targetColor = cv
      ? new THREE.Color(cv.r, cv.g, cv.b)
      : new THREE.Color(NEUTRAL.r, NEUTRAL.g, NEUTRAL.b);

    // -- resolve target intensities ----------------------------------------

    const energy = presence?.vibe.energy ?? 0;
    const focus = presence?.vibe.focusDensity ?? 0;
    const confidence = presence?.systemState.confidenceScore ?? 0.5;
    const isActive = presence !== null;

    const a = anim.current;

    const targetAmbient = isActive ? 0.15 + energy * 0.25 : 0.1;
    const targetDir = isActive ? 0.3 + energy * 0.6 : 0.15;
    const targetPointIntensity = isActive ? 0.5 + confidence * 1.8 : 0.2;
    const targetPointDistance = isActive ? 5.5 - confidence * 2.5 : 6;

    // -- blink modulation --------------------------------------------------

    const blinkHz = cv?.blinkHz ?? 0;
    const blink = blinkHz > 0
      ? 0.5 + 0.5 * Math.sin(t * blinkHz * Math.PI * 2)
      : 1;

    // -- smooth-interpolate lights -----------------------------------------

    if (ambientRef.current) {
      ambientRef.current.color.lerp(targetColor, delta * LERP_LIGHT_COLOR);
      a.ambientIntensity = lerp(a.ambientIntensity, targetAmbient, delta * LERP_LIGHT_INTENSITY);
      ambientRef.current.intensity = a.ambientIntensity;
    }

    if (dirRef.current) {
      dirRef.current.color.lerp(targetColor, delta * LERP_LIGHT_COLOR);
      a.dirIntensity = lerp(a.dirIntensity, targetDir, delta * LERP_LIGHT_INTENSITY);
      dirRef.current.intensity = a.dirIntensity;
    }

    if (pointRef.current) {
      pointRef.current.color.lerp(targetColor, delta * LERP_LIGHT_COLOR);
      a.pointIntensity = lerp(a.pointIntensity, targetPointIntensity, delta * LERP_LIGHT_INTENSITY);
      a.pointDistance = lerp(a.pointDistance, targetPointDistance, delta * LERP_POINT_DISTANCE);
      pointRef.current.intensity = a.pointIntensity * blink;
      pointRef.current.distance = a.pointDistance;
    }

    // -- holographic table elements ----------------------------------------

    if (ringRef.current) {
      ringRef.current.rotation.y += delta * (0.2 + focus * 0.4);

      a.ringOpacity = lerp(a.ringOpacity, 0.3 + energy * 0.4, delta * 0.5);
      const ringMat = ringRef.current.material as THREE.MeshBasicMaterial;
      ringMat.opacity = a.ringOpacity * blink;
      ringMat.color.copy(targetColor);
    }

    if (beamRef.current) {
      a.beamOpacity = lerp(a.beamOpacity, 0.1 + confidence * 0.3, delta * 0.5);
      const beamMat = beamRef.current.material as THREE.MeshPhysicalMaterial;
      beamMat.opacity = a.beamOpacity * blink;
      beamMat.color.copy(targetColor);
      (beamMat.emissive as THREE.Color).copy(targetColor);
    }

    if (tableSurfaceRef.current) {
      const surfaceMat = tableSurfaceRef.current.material as THREE.MeshPhysicalMaterial;
      (surfaceMat.emissive as THREE.Color).copy(targetColor);
      surfaceMat.emissiveIntensity = 0.05 + focus * 0.15;
    }
  });

  // --------------------------------------------------
  // Scene graph
  // --------------------------------------------------

  return (
    <group>
      {/* ---- Lighting ------------------------------------------------ */}

      <ambientLight ref={ambientRef} intensity={0.2} />

      <directionalLight
        ref={dirRef}
        position={[4, 6, 3]}
        intensity={0.5}
      />

      <pointLight
        ref={pointRef}
        position={[0, 0.7, 0]}
        intensity={1.0}
        distance={5}
        decay={1.5}
      />

      {/* ---- Holographic command table -------------------------------- */}

      {/* Table surface — dark metallic plinth */}
      <mesh
        ref={tableSurfaceRef}
        position={[0, 0, 0]}
        rotation={[-Math.PI / 2, 0, 0]}
      >
        <cylinderGeometry args={[1.2, 1.4, 0.08, 48]} />
        <meshPhysicalMaterial
          color="#0a0a1a"
          metalness={0.95}
          roughness={0.25}
          emissive="#00d4ff"
          emissiveIntensity={0.05}
          transparent
          opacity={0.8}
        />
      </mesh>

      {/* Holographic scan-ring on the table surface */}
      <mesh
        ref={ringRef}
        position={[0, 0.05, 0]}
        rotation={[-Math.PI / 2, 0, 0]}
      >
        <ringGeometry args={[0.9, 1.15, 64]} />
        <meshBasicMaterial
          color="#00d4ff"
          transparent
          opacity={0.4}
          side={THREE.DoubleSide}
        />
      </mesh>

      {/* Central light beam / data-column */}
      <mesh ref={beamRef} position={[0, 0.45, 0]}>
        <cylinderGeometry args={[0.04, 0.12, 0.7, 8]} />
        <meshPhysicalMaterial
          color="#00d4ff"
          emissive="#00d4ff"
          emissiveIntensity={0.4}
          transparent
          opacity={0.2}
          roughness={0.1}
          metalness={0.3}
        />
      </mesh>
    </group>
  );
}
