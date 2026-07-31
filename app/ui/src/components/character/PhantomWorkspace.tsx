/**
 * PhantomWorkspace — full-screen R3F Canvas composing the cosmic environment,
 * state-driven particle system, lighting, and stage-change dispatched FX.
 *
 * No fake timers or progress bars. Every visual state transition is driven
 * exclusively by live Zustand pipeline store selectors.
 */

import { useRef, useMemo } from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { Stars } from '@react-three/drei';
import * as THREE from 'three';
import { usePipelineStore } from '../../core/store';
import { useCharacterAssetStore } from '../../core/character-asset-store';
import { lerp } from '../../lib/utils';
import QuantumParticles from './QuantumParticles';

// ---------------------------------------------------------------------------
// Constants
// ---------------------------------------------------------------------------

const LERP_LIGHT = 0.6;
const LERP_ENV = 0.4;
const STAGE_COLORS: Record<string, string> = {
  planner: '#00d4ff',
  research: '#7c3aed',
  script: '#a78bfa',
  asset_collection: '#f59e0b',
  voiceover: '#10b981',
  video_generation: '#ef4444',
  subtitles: '#38bdf8',
  thumbnail: '#fbbf24',
  metadata: '#3b82f6',
  upload: '#10b981',
  notification: '#a78bfa',
};

// ---------------------------------------------------------------------------
// SceneEnvironment — inner component inside <Canvas>
// ---------------------------------------------------------------------------

function SceneEnvironment() {
  const { scene } = useThree();

  // ── Pipeline state selectors ────────────────────────────────────────
  const phase = usePipelineStore((s) => s.phase);
  const currentStage = usePipelineStore((s) => s.currentStage);
  const completedStages = usePipelineStore((s) => s.completedStages);
  const guardianMood = usePipelineStore((s) => s.guardianMood);

  // ── Character asset state ───────────────────────────────────────────
  const meshUrl = useCharacterAssetStore((s) => s.meshUrl);

  // ── Refs ─────────────────────────────────────────────────────────────
  const ambientRef = useRef<THREE.AmbientLight>(null);
  const dirRef = useRef<THREE.DirectionalLight>(null);
  const dirTargetRef = useRef<THREE.Object3D>(null);
  const starsRef = useRef<THREE.Group>(null);
  const ringBurstRef = useRef<THREE.Mesh>(null);

  // LERP-comfortable values stored outside React state.
  const anim = useRef({
    ambientIntensity: 0.15,
    dirIntensity: 0.8,
    dirColor: new THREE.Color('#c0c8e0'),
    envHeat: 0,
    ringScale: 1,
    ringOpacity: 0,
  });

  // ── Scene background ────────────────────────────────────────────────
  useMemo(() => {
    scene.background = new THREE.Color('#000000');
    scene.fog = new THREE.FogExp2('#000000', 0.035);
  }, [scene]);

  // ── Animation loop ──────────────────────────────────────────────────
  useFrame((state, delta) => {
    const t = state.clock.elapsedTime;

    // ---- star drift ---------------------------------------------------
    if (starsRef.current) {
      starsRef.current.rotation.y += delta * 0.008;
      starsRef.current.rotation.x += delta * 0.002;
    }

    // ---- resolve stage colour tint ------------------------------------
    const stageId = currentStage || 'planner';
    const stageColor = new THREE.Color(STAGE_COLORS[stageId] || '#00d4ff');
    const isCompleted = phase === 'completed';
    const isFailed = phase === 'failed' || guardianMood === 'react_negative';
    const isRendering = stageId === 'video_generation';

    // ---- heat / emissive intensity ------------------------------------
    const targetHeat = isRendering ? 1 : isCompleted ? 0.3 : 0;
    anim.current.envHeat = lerp(anim.current.envHeat, targetHeat, delta * LERP_ENV);

    // ---- dim lights during render, brighten on complete ---------------
    let targetAmbient = 0.15;
    let targetDir = 0.8;
    if (isRendering) {
      targetAmbient = 0.03;
      targetDir = 0.15;
    } else if (isCompleted) {
      targetAmbient = 0.3;
      targetDir = 1.2;
    } else if (isFailed) {
      targetAmbient = 0.05;
      targetDir = 0.3;
    }

    anim.current.ambientIntensity = lerp(
      anim.current.ambientIntensity, targetAmbient, delta * LERP_LIGHT,
    );
    anim.current.dirIntensity = lerp(
      anim.current.dirIntensity, targetDir, delta * LERP_LIGHT,
    );

    // ---- tint directional light toward stage colour -------------------
    const moonlight = new THREE.Color('#c0c8e0');
    const tinted = moonlight.clone().lerp(stageColor, isRendering ? 0.6 : 0.15);
    anim.current.dirColor.lerp(tinted, delta * LERP_LIGHT);

    if (ambientRef.current) {
      ambientRef.current.intensity = anim.current.ambientIntensity;
    }
    if (dirRef.current) {
      dirRef.current.intensity = anim.current.dirIntensity;
      dirRef.current.color.copy(anim.current.dirColor);
    }

    // ---- expanding ring burst on upload complete ----------------------
    const justCompleted = completedStages.includes('upload');
    const targetRingScale = justCompleted ? 1.5 + 0.5 * Math.sin(t * 2) : 1;
    const targetRingOpacity = justCompleted ? 0.6 : 0;
    anim.current.ringScale = lerp(anim.current.ringScale, targetRingScale, delta * 2);
    anim.current.ringOpacity = lerp(anim.current.ringOpacity, targetRingOpacity, delta * 2);

    if (ringBurstRef.current) {
      ringBurstRef.current.scale.setScalar(anim.current.ringScale);
      const mat = ringBurstRef.current.material as THREE.MeshBasicMaterial;
      mat.opacity = anim.current.ringOpacity;
    }
  });

  // ── Derived values for static scene graph ───────────────────────────
  const starsOpacity = phase === 'idle' ? 0.4 : 0.7;
  const ringColor = STAGE_COLORS[currentStage || 'planner'] || '#00d4ff';
  const meshLoaded = meshUrl !== null;

  return (
    <>
      {/* ── Lighting ──────────────────────────────────────────────── */}
      <ambientLight ref={ambientRef} intensity={0.15} color="#404060" />
      <directionalLight
        ref={dirRef}
        position={[5, 8, 4]}
        intensity={0.8}
        color="#c0c8e0"
        target={dirTargetRef.current || undefined}
      />
      <object3D ref={dirTargetRef} position={[0, 0, 0]} />
      <pointLight position={[-3, 1, 2]} intensity={0.2} color="#7c3aed" decay={2} />

      {/* ── Moonbeam silver accent ────────────────────────────────── */}
      <spotLight
        position={[0, 6, 2]}
        angle={0.3}
        penumbra={0.8}
        intensity={0.3}
        color="#e0e8ff"
        distance={12}
        decay={1.5}
      />

      {/* ── Stars (Drei) ──────────────────────────────────────────── */}
      <group ref={starsRef}>
        <Stars
          radius={120}
          depth={60}
          count={3000}
          factor={4}
          saturation={0.3}
          fade
          speed={0.3}
        />
      </group>

      {/* ── State-driven particle field ───────────────────────────── */}
      <QuantumParticles />

      {/* ── Upload completion ring burst ──────────────────────────── */}
      <mesh ref={ringBurstRef} position={[0, 0, -2]} rotation={[-Math.PI / 2, 0, 0]}>
        <ringGeometry args={[0.8, 1.6, 64]} />
        <meshBasicMaterial
          color={ringColor}
          transparent
          opacity={0}
          side={THREE.DoubleSide}
          blending={THREE.AdditiveBlending}
          depthWrite={false}
        />
      </mesh>

      {/* ── Stage-change dispatched FX groups ─────────────────────── */}
      <StageDispatchedFX phase={phase} currentStage={currentStage} clock={undefined} />

      {/* ── Character mesh staging platform indicator ─────────────── */}
      {meshLoaded && (
        <mesh position={[0, -0.5, 0]} rotation={[-Math.PI / 2, 0, 0]}>
          <ringGeometry args={[0.3, 0.45, 32]} />
          <meshBasicMaterial
            color="#00d4ff"
            transparent
            opacity={0.15}
            side={THREE.DoubleSide}
            blending={THREE.AdditiveBlending}
            depthWrite={false}
          />
        </mesh>
      )}
    </>
  );
}

// ---------------------------------------------------------------------------
// StageDispatchedFX — ephemeral mesh groups that mount on stage transitions
// ---------------------------------------------------------------------------

function StageDispatchedFX({
  phase,
  currentStage,
}: {
  phase: string;
  currentStage: string | null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  clock?: any;
}) {
  const fxRef = useRef<THREE.Group>(null);
  const opacityRef = useRef(0);
  const targetOpacityRef = useRef(0);

  useFrame((state, delta) => {
    if (!fxRef.current) return;
    targetOpacityRef.current = phase === 'running' && currentStage ? 0.2 : 0;
    opacityRef.current = lerp(opacityRef.current, targetOpacityRef.current, delta * 1.5);
    fxRef.current.children.forEach((child) => {
      if (child instanceof THREE.Mesh) {
        const mat = child.material as THREE.MeshBasicMaterial;
        mat.opacity = opacityRef.current;
      }
    });
    fxRef.current.rotation.y += delta * 0.1;
  });

  const stage = currentStage || '';
  const isResearch = stage === 'research';
  const isScript = stage === 'script';
  const isRendering = stage === 'video_generation';

  // Blueprint wireframes for research stage
  const researchMeshes = useMemo(() => {
    if (!isResearch) return null;
    return Array.from({ length: 6 }, (_, i) => ({
      angle: (i / 6) * Math.PI * 2,
      radius: 0.8 + Math.random() * 0.3,
      height: 0.3 + Math.random() * 0.2,
    }));
  }, [isResearch]);

  // Floating parchment positions for script stage
  const scriptMeshes = useMemo(() => {
    if (!isScript) return null;
    return Array.from({ length: 5 }, (_, i) => ({
      x: (i - 2) * 0.25,
      y: 0.2 + Math.random() * 0.2,
      z: -0.3 + Math.random() * 0.6,
      rot: (Math.random() - 0.5) * 0.3,
    }));
  }, [isScript]);

  // Emissive engine glow rings for rendering stage
  const renderEngines = useMemo(() => {
    if (!isRendering) return null;
    return Array.from({ length: 3 }, (_, i) => ({
      radius: 0.3 + i * 0.15,
      yOffset: (i - 1) * 0.12,
    }));
  }, [isRendering]);

  return (
    <group ref={fxRef}>
      {/* Research: blueprint wireframes */}
      {isResearch && researchMeshes?.map((d, i) => (
        <mesh
          key={`research-${i}`}
          position={[
            Math.cos(d.angle) * d.radius,
            Math.sin(d.angle) * 0.1,
            Math.sin(d.angle) * d.radius,
          ]}
          rotation={[Math.random(), Math.random(), Math.random()]}
        >
          <boxGeometry args={[0.08, d.height, 0.04]} />
          <meshBasicMaterial
            color="#7c3aed"
            wireframe
            transparent
            opacity={0}
          />
        </mesh>
      ))}

      {/* Script: floating parchment sheets */}
      {isScript && scriptMeshes?.map((d, i) => (
        <mesh
          key={`script-${i}`}
          position={[d.x, d.y, d.z]}
          rotation={[d.rot, d.rot * 0.5, d.rot]}
        >
          <planeGeometry args={[0.15, 0.2]} />
          <meshBasicMaterial
            color="#a78bfa"
            transparent
            opacity={0}
            side={THREE.DoubleSide}
          />
        </mesh>
      ))}

      {/* Rendering: emissive engine rings */}
      {isRendering && renderEngines?.map((d, i) => (
        <mesh
          key={`engine-${i}`}
          position={[0, d.yOffset, 0]}
          rotation={[-Math.PI / 2, 0, 0]}
        >
          <ringGeometry args={[d.radius, d.radius + 0.04, 32]} />
          <meshBasicMaterial
            color="#ef4444"
            transparent
            opacity={0}
            side={THREE.DoubleSide}
            blending={THREE.AdditiveBlending}
            depthWrite={false}
          />
        </mesh>
      ))}
    </group>
  );
}

// ---------------------------------------------------------------------------
// PhantomWorkspace — root export
// ---------------------------------------------------------------------------

export default function PhantomWorkspace() {
  return (
    <div className="fixed inset-0 z-0 pointer-events-none">
      <Canvas
        camera={{ position: [0, 0.8, 3.5], fov: 45 }}
        dpr={[1, 2]}
        gl={{
          antialias: true,
          alpha: false,
          powerPreference: 'high-performance',
        }}
      >
        <SceneEnvironment />
      </Canvas>
    </div>
  );
}
