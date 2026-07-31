import { useRef, useMemo } from 'react';
import { useFrame } from '@react-three/fiber';
import * as THREE from 'three';
import { usePipelineStore } from '../../core/store';

const SHARD_COUNT = 10;
const CORE_COLOR = new THREE.Color('#00d4ff');
const SHARD_COLORS = ['#00d4ff', '#7c3aed', '#66e6ff', '#a78bfa'];
const PI2 = Math.PI * 2;

interface ShardData {
  angle: number;
  radius: number;
  yOffset: number;
  speed: number;
  phase: number;
  color: THREE.Color;
  scale: number;
}

function createShardData(): ShardData[] {
  return Array.from({ length: SHARD_COUNT }, (_, i) => ({
    angle: (i / SHARD_COUNT) * PI2,
    radius: 0.5 + Math.random() * 0.25,
    yOffset: (Math.random() - 0.5) * 0.4,
    speed: 0.4 + Math.random() * 0.6,
    phase: Math.random() * PI2,
    color: new THREE.Color(SHARD_COLORS[i % SHARD_COLORS.length]),
    scale: 0.4 + Math.random() * 0.6,
  }));
}

export default function GuardianModel() {
  const groupRef = useRef<THREE.Group>(null);
  const coreRef = useRef<THREE.Mesh>(null);
  const coreInnerRef = useRef<THREE.Mesh>(null);
  const eyeRef = useRef<THREE.Mesh>(null);
  const haloRef = useRef<THREE.Mesh>(null);
  const halo2Ref = useRef<THREE.Mesh>(null);
  const shardRefs = useRef<(THREE.Mesh | null)[]>(Array(SHARD_COUNT).fill(null));
  const shardData = useRef<ShardData[]>(createShardData());
  const particlesRef = useRef<THREE.Points>(null);

  const guardianMood = usePipelineStore((s) => s.guardianMood);
  const phase = usePipelineStore((s) => s.phase);

  const particlePositions = useMemo(() => {
    const positions = new Float32Array(200 * 3);
    for (let i = 0; i < 200; i++) {
      positions[i * 3] = (Math.random() - 0.5) * 3;
      positions[i * 3 + 1] = -Math.random() * 4;
      positions[i * 3 + 2] = (Math.random() - 0.5) * 3;
    }
    return positions;
  }, []);

  useFrame((state, delta) => {
    if (!groupRef.current || !coreRef.current || !eyeRef.current) return;
    const t = state.clock.elapsedTime;

    const isTriumph = guardianMood === 'triumph' || phase === 'completed';
    const isSpeaking = guardianMood === 'speaking';
    const moodIntensity = isTriumph ? 1.5 : isSpeaking ? 1.2 : 1;
    const pulseSpeed = isTriumph ? 3 : isSpeaking ? 1.5 : 0.8;

    groupRef.current.position.y = Math.sin(t * 0.5) * 0.08 * moodIntensity;

    if (isTriumph) {
      groupRef.current.position.y += 0.3 * (1 - Math.exp(-t * 2));
    }

    if (coreRef.current) {
      coreRef.current.rotation.x += delta * 0.2 * moodIntensity;
      coreRef.current.rotation.y += delta * 0.3 * moodIntensity;

      const corePulse = Math.sin(t * pulseSpeed) * 0.15 + 0.85;
      const mat = coreRef.current.material as THREE.MeshPhysicalMaterial;
      mat.emissiveIntensity = corePulse * 0.8 * moodIntensity;
      mat.opacity = 0.6 + corePulse * 0.3;
    }

    if (coreInnerRef.current) {
      const innerPulse = Math.sin(t * pulseSpeed * 1.5) * 0.3 + 0.7;
      const mat = coreInnerRef.current.material as THREE.MeshBasicMaterial;
      mat.opacity = innerPulse * 0.6 * moodIntensity;
    }

    if (eyeRef.current) {
      const eyePulse = Math.sin(t * pulseSpeed * 2) * 0.15 + 0.85;
      const mat = eyeRef.current.material as THREE.MeshBasicMaterial;
      mat.opacity = eyePulse * moodIntensity;

      if (isTriumph) {
        eyeRef.current.scale.y = 1 + Math.sin(t * 4) * 0.3;
      }
    }

    if (haloRef.current) {
      haloRef.current.rotation.z += delta * 0.3 * moodIntensity;
      haloRef.current.rotation.x += delta * 0.15 * moodIntensity;
      const haloMat = haloRef.current.material as THREE.MeshBasicMaterial;
      haloMat.opacity = isTriumph ? 0.4 : 0.12;
    }

    if (halo2Ref.current) {
      halo2Ref.current.rotation.z -= delta * 0.2 * moodIntensity;
      halo2Ref.current.rotation.x += delta * 0.2 * moodIntensity;
      const halo2Mat = halo2Ref.current.material as THREE.MeshBasicMaterial;
      halo2Mat.opacity = isTriumph ? 0.3 : 0.08;
    }

    shardData.current.forEach((data, i) => {
      const shard = shardRefs.current[i];
      if (!shard) return;

      data.angle += delta * data.speed * moodIntensity;
      const radiusMult = isTriumph
        ? 1 + 0.8 * (1 - Math.exp(-t * 2))
        : 1;
      const yAnim = Math.sin(t * data.speed + data.phase) * 0.1;

      shard.position.x = Math.cos(data.angle) * data.radius * radiusMult;
      shard.position.z = Math.sin(data.angle) * data.radius * radiusMult;
      shard.position.y = data.yOffset + yAnim;

      shard.rotation.x += delta * 0.5;
      shard.rotation.y += delta * 0.7 * moodIntensity;
    });

    if (particlesRef.current) {
      const positions = particlesRef.current.geometry.attributes.position
        .array as Float32Array;
      for (let i = 0; i < 200; i++) {
        positions[i * 3 + 1] -= delta * (0.3 + Math.random() * 0.2) * moodIntensity;
        if (positions[i * 3 + 1] < -4) {
          positions[i * 3 + 1] = 0;
          positions[i * 3] = (Math.random() - 0.5) * 3;
          positions[i * 3 + 2] = (Math.random() - 0.5) * 3;
        }
      }
      particlesRef.current.geometry.attributes.position.needsUpdate = true;
      (particlesRef.current.material as THREE.PointsMaterial).opacity =
        isTriumph ? 0.8 : 0.3;
      (particlesRef.current.material as THREE.PointsMaterial).size =
        isTriumph ? 0.03 : 0.015;
    }
  });

  const glowColor = useMemo(() => {
    if (guardianMood === 'triumph' || phase === 'completed') return '#fcd34d';
    if (guardianMood === 'speaking') return '#66e6ff';
    return '#00d4ff';
  }, [guardianMood, phase]);

  return (
    <group ref={groupRef} position={[0, -0.3, 0]}>
      <mesh ref={coreRef}>
        <icosahedronGeometry args={[0.45, 1]} />
        <meshPhysicalMaterial
          color={glowColor}
          emissive={glowColor}
          emissiveIntensity={0.6}
          transparent
          opacity={0.8}
          roughness={0.1}
          metalness={0.9}
          wireframe={false}
          clearcoat={0.3}
        />
      </mesh>

      <mesh ref={coreInnerRef}>
        <icosahedronGeometry args={[0.3, 0]} />
        <meshBasicMaterial
          color={glowColor}
          transparent
          opacity={0.4}
          wireframe
        />
      </mesh>

      <mesh ref={eyeRef} position={[0, 0.02, 0.4]}>
        <boxGeometry args={[0.65, 0.06, 0.02]} />
        <meshBasicMaterial
          color="#ffffff"
          transparent
          opacity={0.95}
        />
      </mesh>

      <pointLight
        position={[0, 0, 0]}
        intensity={1.5}
        color={glowColor}
        distance={3}
        decay={2}
      />

      <mesh ref={haloRef} rotation={[Math.PI / 3, 0, 0]}>
        <ringGeometry args={[0.65, 0.8, 64]} />
        <meshBasicMaterial
          color={glowColor}
          transparent
          opacity={0.12}
          side={THREE.DoubleSide}
        />
      </mesh>

      <mesh ref={halo2Ref} rotation={[Math.PI / 4, 0.5, 0]}>
        <ringGeometry args={[0.85, 0.95, 64]} />
        <meshBasicMaterial
          color="#7c3aed"
          transparent
          opacity={0.08}
          side={THREE.DoubleSide}
        />
      </mesh>

      {shardData.current.map((data, i) => (
        <mesh
          key={i}
          ref={(el) => {
            shardRefs.current[i] = el;
          }}
          position={[
            Math.cos(data.angle) * data.radius,
            data.yOffset,
            Math.sin(data.angle) * data.radius,
          ]}
          scale={data.scale}
        >
          <octahedronGeometry args={[0.1, 0]} />
          <meshPhysicalMaterial
            color={data.color}
            emissive={data.color}
            emissiveIntensity={0.3}
            transparent
            opacity={0.7}
            roughness={0.2}
            metalness={0.8}
          />
        </mesh>
      ))}

      <points ref={particlesRef}>
        <bufferGeometry>
          <bufferAttribute
            attach="attributes-position"
            count={200}
            array={particlePositions}
            itemSize={3}
          />
        </bufferGeometry>
        <pointsMaterial
          color={glowColor}
          size={0.015}
          transparent
          opacity={0.3}
          blending={THREE.AdditiveBlending}
          depthWrite={false}
        />
      </points>
    </group>
  );
}
