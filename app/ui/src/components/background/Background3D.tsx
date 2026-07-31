import { useRef, useMemo } from 'react';
import { Canvas, useFrame, useThree } from '@react-three/fiber';
import { Stars } from '@react-three/drei';
import * as THREE from 'three';
import { usePipelineStore } from '../../core/store';
import { PHASE_COLORS } from '../../lib/constants';

function lerpColor(a: THREE.Color, b: THREE.Color, t: number): THREE.Color {
  return new THREE.Color().copy(a).lerp(b, t);
}

function colorFromHex(h: string): THREE.Color {
  return new THREE.Color(h);
}

function SceneEnvironment() {
  const phase = usePipelineStore((s) => s.phase);
  const currentStage = usePipelineStore((s) => s.currentStage);
  const completedStages = usePipelineStore((s) => s.completedStages);
  const { scene } = useThree();

  const targetBg = useRef(colorFromHex(PHASE_COLORS.idle.bg));
  const currentBg = useRef(colorFromHex(PHASE_COLORS.idle.bg));
  const targetFog = useRef(colorFromHex(PHASE_COLORS.idle.fog));
  const currentFog = useRef(colorFromHex(PHASE_COLORS.idle.fog));

  const ringRef = useRef<THREE.Mesh>(null);
  const ringRef2 = useRef<THREE.Mesh>(null);

  const stageIndex = currentStage
    ? ['planner', 'research', 'script', 'asset_collection', 'voiceover', 'video_generation', 'subtitles', 'thumbnail', 'metadata', 'upload', 'notification'].indexOf(currentStage)
    : -1;

  const completedCount = completedStages.length;

  useFrame((_state, delta) => {
    if (phase === 'idle') {
      targetBg.current = colorFromHex(PHASE_COLORS.idle.bg);
      targetFog.current = colorFromHex(PHASE_COLORS.idle.fog);
    } else if (phase === 'completed') {
      targetBg.current = colorFromHex(PHASE_COLORS.completed.bg);
      targetFog.current = colorFromHex(PHASE_COLORS.completed.fog);
    } else {
      const stage = currentStage || 'planner';
      const colors = PHASE_COLORS[stage as keyof typeof PHASE_COLORS] || PHASE_COLORS.planner;
      targetBg.current = colorFromHex(colors.bg);
      targetFog.current = colorFromHex(colors.fog);
    }

    currentBg.current.lerp(targetBg.current, delta * 0.5);
    currentFog.current.lerp(targetFog.current, delta * 0.5);

    scene.background = currentBg.current;
    scene.fog = new THREE.Fog(currentFog.current, 8, 20);

    if (ringRef.current) {
      ringRef.current.rotation.z += delta * 0.05;
      ringRef.current.rotation.x += delta * 0.03;
    }
    if (ringRef2.current) {
      ringRef2.current.rotation.z -= delta * 0.03;
      ringRef2.current.rotation.x += delta * 0.04;
    }
  });

  const ringIntensity = phase === 'running' ? 0.15 : 0.06;
  const ringColor = useMemo(() => {
    const stage = currentStage || 'planner';
    const colors = PHASE_COLORS[stage as keyof typeof PHASE_COLORS] || PHASE_COLORS.planner;
    return colors.accent;
  }, [currentStage, phase]);

  const hasCompleted = completedCount > 0;
  const progressWidth = hasCompleted ? completedCount / 11 : 0;

  return (
    <>
      <ambientLight intensity={0.2} />
      <pointLight position={[0, 3, 2]} intensity={0.5} color="#00d4ff" />
      <pointLight position={[-2, -1, 3]} intensity={0.3} color="#7c3aed" />

      <Stars radius={80} depth={40} count={2000} factor={3} saturation={0.6} fade speed={0.5} />

      <mesh ref={ringRef} position={[0, 0, -3]} rotation={[Math.PI / 4, 0, 0]}>
        <torusGeometry args={[2.5, 0.02, 16, 100]} />
        <meshBasicMaterial color={ringColor} transparent opacity={ringIntensity} />
      </mesh>

      <mesh ref={ringRef2} position={[0, 0, -4]} rotation={[Math.PI / 3, 0.5, 0]}>
        <torusGeometry args={[3.5, 0.015, 16, 100]} />
        <meshBasicMaterial color="#7c3aed" transparent opacity={ringIntensity * 0.7} />
      </mesh>

      {phase === 'running' && (
        <mesh position={[0, -1.8, -2]} rotation={[-Math.PI / 2, 0, 0]}>
          <planeGeometry args={[10, 10]} />
          <meshBasicMaterial
            color={ringColor}
            transparent
            opacity={0.03 * (progressWidth || 0.1)}
          />
        </mesh>
      )}
    </>
  );
}

export default function Background3D() {
  return (
    <div className="fixed inset-0 z-0 pointer-events-none">
      <Canvas
        camera={{ position: [0, 0.5, 4], fov: 50 }}
        dpr={[1, 2]}
        gl={{ antialias: true, alpha: false }}
      >
        <SceneEnvironment />
      </Canvas>
    </div>
  );
}
