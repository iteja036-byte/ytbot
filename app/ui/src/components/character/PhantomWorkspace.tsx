/**
 * PhantomWorkspace — full-screen R3F Canvas composing the cosmic environment,
 * state-driven particle system, lighting, and stage-change dispatched FX.
 *
 * No fake timers or progress bars. Every visual state transition is driven
 * exclusively by live Zustand pipeline store selectors.
 */

import { useEffect, useMemo, useRef } from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { Stars } from '@react-three/drei';
import * as THREE from 'three';
import { usePipelineStore } from '../../core/store';
import { useCharacterAssetStore } from '../../core/character-asset-store';
import { usePresence, type PresenceData } from '../../core/use-presence';
import { useVisualIntent } from '../../core/use-visual-intent';
import AmbientWorkspace from '../effects/AmbientWorkspace';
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

function SceneEnvironment({
  currentPresence,
}: {
  currentPresence: PresenceData | null;
}) {
  const { scene } = useThree();

  // ── Pipeline state selectors ────────────────────────────────────────
  const phase = usePipelineStore((s) => s.phase);
  const currentStage = usePipelineStore((s) => s.currentStage);
  const completedStages = usePipelineStore((s) => s.completedStages);
  const guardianMood = usePipelineStore((s) => s.guardianMood);

  const visualManifest = useVisualIntent(currentPresence ?? null);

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
  useEffect(() => {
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

      {/* ── Visual intent ambient workspace ───────────────────────── */}
      <AmbientWorkspace manifest={visualManifest} presence={currentPresence} />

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
  const isUpload = stage === 'upload';

  return (
    <group ref={fxRef}>
      {isResearch && (
        <group>
          <mesh position={[0, 0.2, -1]} rotation={[Math.PI / 2, 0, 0]}>
            <circleGeometry args={[0.9, 64]} />
            <meshStandardMaterial
              color="#7c3aed"
              transparent
              opacity={0.06}
              side={THREE.DoubleSide}
            />
          </mesh>
          <mesh position={[0, 0.2, -1]} rotation={[Math.PI / 2, 0, 0]}>
            <ringGeometry args={[0.5, 0.65, 64]} />
            <meshBasicMaterial
              color="#7c3aed"
              transparent
              opacity={0.12}
              side={THREE.DoubleSide}
            />
          </mesh>
        </group>
      )}

      {isScript && (
        <group>
          <mesh position={[-0.45, 0.25, -1.1]} rotation={[0.2, 0.3, 0]}>
            <planeGeometry args={[0.18, 0.27]} />
            <meshBasicMaterial
              color="#a78bfa"
              transparent
              opacity={0.12}
              side={THREE.DoubleSide}
            />
          </mesh>
          <mesh position={[0.4, 0.15, -1.05]} rotation={[-0.15, -0.2, 0]}>
            <planeGeometry args={[0.16, 0.22]} />
            <meshBasicMaterial
              color="#a78bfa"
              transparent
              opacity={0.1}
              side={THREE.DoubleSide}
            />
          </mesh>
        </group>
      )}

      {isRendering && (
        <group>
          <mesh position={[0, -0.55, -1]} rotation={[0, 0, 0]}>
            <ringGeometry args={[0.28, 0.36, 64]} />
            <meshBasicMaterial
              color="#ef4444"
              transparent
              opacity={0.12}
              side={THREE.DoubleSide}
            />
          </mesh>
          <mesh position={[0, -0.5, -1]} rotation={[0, 0, 0]}>
            <ringGeometry args={[0.42, 0.52, 64]} />
            <meshBasicMaterial
              color="#f97316"
              transparent
              opacity={0.08}
              side={THREE.DoubleSide}
            />
          </mesh>
        </group>
      )}

      {isUpload && (
        <group>
          <mesh position={[0, -0.3, -0.8]} rotation={[Math.PI / 2, 0, 0]}>
            <ringGeometry args={[0.42, 0.55, 64]} />
            <meshBasicMaterial
              color="#10b981"
              transparent
              opacity={0.18}
              side={THREE.DoubleSide}
            />
          </mesh>
          <mesh position={[0, -0.1, -0.75]} rotation={[Math.PI / 2, 0, 0]}>
            <ringGeometry args={[0.16, 0.22, 64]} />
            <meshBasicMaterial
              color="#34d399"
              transparent
              opacity={0.2}
              side={THREE.DoubleSide}
            />
          </mesh>
        </group>
      )}
    </group>
  );
}

// ---------------------------------------------------------------------------
// PhantomWorkspace — root export
// ---------------------------------------------------------------------------

export default function PhantomWorkspace() {
  const currentStage = usePipelineStore((s) => s.currentStage);
  const { currentPresence, isConnected } = usePresence();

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
        <SceneEnvironment currentPresence={currentPresence} />
      </Canvas>

      <div
        style={{
          position: 'absolute',
          top: 16,
          left: '50%',
          transform: 'translateX(-50%)',
          padding: '0.5rem 1rem',
          borderRadius: 9999,
          background: 'rgba(15, 23, 42, 0.72)',
          color: '#f8fafc',
          fontSize: '0.85rem',
          backdropFilter: 'blur(10px)',
          pointerEvents: 'none',
        }}
      >
        <span style={{ fontWeight: 600, marginRight: 8 }}>
          {currentStage ? `Stage: ${currentStage}` : 'Awaiting pipeline...'}
        </span>
        <span style={{ opacity: 0.8 }}>
          {isConnected ? 'Presence live' : 'Presence disconnected'}
        </span>
      </div>
    </div>
  );
}
