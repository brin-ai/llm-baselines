"""
Gerenciador de recursos Docker para execução paralela.
"""
import subprocess
import threading
import time
import logging
from typing import Optional, Dict, List, Tuple
from dataclasses import dataclass


@dataclass
class DockerResources:
    """Recursos Docker alocados para um worker."""
    worker_id: str
    network_name: Optional[str] = None
    port_mappings: Dict[int, int] = None  # original_port -> mapped_port
    container_prefix: str = ""
    
    def __post_init__(self):
        if self.port_mappings is None:
            self.port_mappings = {}


class DockerResourceManager:
    """
    Gerencia isolamento de recursos Docker para execução paralela.
    
    Responsabilidades:
    1. Gerar nomes únicos de containers/networks por worker
    2. Criar/destruir redes Docker isoladas
    3. Remapear portas dinamicamente
    4. Lock global para docker prune (evita race conditions)
    """
    
    def __init__(self, isolation_mode: str = "network", port_range: Tuple[int, int] = (10000, 20000)):
        """
        Args:
            isolation_mode: "network" para usar redes Docker isoladas, "none" para não isolar
            port_range: Range de portas disponíveis para remapeamento
        """
        self.isolation_mode = isolation_mode
        self.port_range_start, self.port_range_end = port_range
        self._next_port = self.port_range_start
        self._port_lock = threading.Lock()
        self._prune_lock = threading.Lock()
        self._active_networks: Dict[str, str] = {}  # worker_id -> network_name
        self._active_workers: Dict[str, DockerResources] = {}
        self._worker_lock = threading.Lock()
        
        self.logger = logging.getLogger(__name__)
    
    def allocate_resources(self, worker_id: str, repository: str) -> DockerResources:
        """
        Aloca recursos Docker para um worker.
        
        Args:
            worker_id: ID único do worker
            repository: Nome do repositório (usado para prefixos)
        
        Returns:
            DockerResources com recursos alocados
        """
        with self._worker_lock:
            if worker_id in self._active_workers:
                self.logger.warning(f"Worker {worker_id} já tem recursos alocados")
                return self._active_workers[worker_id]
            
            # Gerar prefixo único para containers
            timestamp = int(time.time())
            container_prefix = f"{repository}-w{worker_id}-{timestamp}"
            
            # Criar rede isolada se necessário
            network_name = None
            if self.isolation_mode == "network":
                network_name = f"gwt-net-{worker_id}-{timestamp}"
                if self._create_docker_network(network_name):
                    self._active_networks[worker_id] = network_name
                else:
                    self.logger.warning(f"Falha ao criar rede {network_name}, continuando sem isolamento")
            
            resources = DockerResources(
                worker_id=worker_id,
                network_name=network_name,
                container_prefix=container_prefix,
                port_mappings={}
            )
            
            self._active_workers[worker_id] = resources
            self.logger.info(f"Recursos alocados para worker {worker_id}: prefix={container_prefix}, network={network_name}")
            return resources
    
    def release_resources(self, worker_id: str):
        """
        Libera recursos Docker de um worker.
        
        Args:
            worker_id: ID do worker
        """
        with self._worker_lock:
            if worker_id not in self._active_workers:
                return
            
            resources = self._active_workers[worker_id]
            
            # Remover rede Docker se criada
            if resources.network_name:
                self._remove_docker_network(resources.network_name)
                self._active_networks.pop(worker_id, None)
            
            del self._active_workers[worker_id]
            self.logger.info(f"Recursos liberados para worker {worker_id}")
    
    def allocate_port(self, worker_id: str, original_port: int) -> int:
        """
        Aloca uma porta mapeada para evitar conflitos.
        
        Args:
            worker_id: ID do worker
            original_port: Porta original desejada
        
        Returns:
            Porta mapeada disponível
        """
        with self._port_lock:
            # Alocar próxima porta disponível
            mapped_port = self._next_port
            self._next_port += 1
            
            if self._next_port >= self.port_range_end:
                self._next_port = self.port_range_start
                self.logger.warning("Range de portas reiniciado - possíveis conflitos!")
            
            # Registrar mapeamento
            if worker_id in self._active_workers:
                self._active_workers[worker_id].port_mappings[original_port] = mapped_port
            
            self.logger.debug(f"Worker {worker_id}: porta {original_port} -> {mapped_port}")
            return mapped_port
    
    def remap_command_ports(self, command: str, worker_id: str, common_ports: List[int] = None) -> str:
        """
        Remapeia portas em um comando Docker.
        
        Args:
            command: Comando original
            worker_id: ID do worker
            common_ports: Lista de portas comuns a remapear (padrão: [3000, 5432, 27017, 6379, 8080])
        
        Returns:
            Comando com portas remapeadas
        """
        if self.isolation_mode == "none":
            return command
        
        if common_ports is None:
            common_ports = [3000, 5432, 27017, 6379, 8080]  # Node, Postgres, Mongo, Redis, HTTP
        
        remapped_command = command
        for port in common_ports:
            port_str = str(port)
            if f":{port_str}" in command or f" {port_str}" in command:
                mapped_port = self.allocate_port(worker_id, port)
                # Remapear -p 3000:3000 para -p 10001:3000
                remapped_command = remapped_command.replace(
                    f"-p {port_str}:{port_str}",
                    f"-p {mapped_port}:{port_str}"
                )
                remapped_command = remapped_command.replace(
                    f":{port_str}:",
                    f":{mapped_port}:"
                )
        
        return remapped_command
    
    def get_network_flag(self, worker_id: str) -> str:
        """
        Retorna flag --network para Docker se isolamento está ativo.
        
        Args:
            worker_id: ID do worker
        
        Returns:
            Flag --network ou string vazia
        """
        if worker_id in self._active_workers:
            network = self._active_workers[worker_id].network_name
            if network:
                return f"--network {network}"
        return ""
    
    def safe_docker_prune(self, preserve_containers: List[str] = None) -> bool:
        """
        Executa docker prune de forma thread-safe.
        
        Usa lock global para evitar race conditions quando múltiplos workers
        tentam fazer prune simultaneamente.
        
        Args:
            preserve_containers: Lista de containers a preservar
        
        Returns:
            True se sucesso, False se falha
        """
        with self._prune_lock:
            self.logger.info("Executando docker prune (thread-safe)...")
            
            if preserve_containers is None:
                preserve_containers = []
            
            # Adicionar containers ativos dos workers à lista de preservação
            for resources in self._active_workers.values():
                if resources.container_prefix:
                    preserve_containers.append(resources.container_prefix)
            
            try:
                # Listar containers parados
                list_cmd = "docker ps -a --filter 'status=exited' --filter 'status=created' --format '{{.Names}}'"
                result = subprocess.run(
                    list_cmd,
                    shell=True,
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=30
                )
                
                if result.returncode == 0 and result.stdout.strip():
                    stopped = [name.strip() for name in result.stdout.strip().split("\n") if name.strip()]
                    
                    # Filtrar containers a remover
                    to_remove = []
                    for container in stopped:
                        should_preserve = False
                        for prefix in preserve_containers:
                            if container.startswith(prefix) or prefix in container:
                                should_preserve = True
                                break
                        if not should_preserve:
                            to_remove.append(container)
                    
                    if to_remove:
                        self.logger.info(f"Removendo {len(to_remove)} containers parados")
                        for container in to_remove:
                            subprocess.run(
                                f"docker rm {container}",
                                shell=True,
                                capture_output=True,
                                check=False,
                                timeout=10
                            )
                
                # Remover imagens dangling
                subprocess.run(
                    "docker image prune -f",
                    shell=True,
                    capture_output=True,
                    check=False,
                    timeout=30
                )
                
                self.logger.info("Docker prune concluído")
                return True
                
            except Exception as e:
                self.logger.error(f"Erro durante docker prune: {e}")
                return False
    
    def _create_docker_network(self, network_name: str) -> bool:
        """Cria rede Docker isolada."""
        try:
            cmd = f"docker network create {network_name}"
            result = subprocess.run(
                cmd,
                shell=True,
                capture_output=True,
                text=True,
                check=False,
                timeout=10
            )
            
            if result.returncode == 0:
                self.logger.debug(f"Rede Docker criada: {network_name}")
                return True
            else:
                self.logger.warning(f"Falha ao criar rede {network_name}: {result.stderr}")
                return False
        except Exception as e:
            self.logger.error(f"Erro ao criar rede Docker: {e}")
            return False
    
    def _remove_docker_network(self, network_name: str):
        """Remove rede Docker."""
        try:
            cmd = f"docker network rm {network_name}"
            subprocess.run(
                cmd,
                shell=True,
                capture_output=True,
                check=False,
                timeout=10
            )
            self.logger.debug(f"Rede Docker removida: {network_name}")
        except Exception as e:
            self.logger.warning(f"Erro ao remover rede Docker {network_name}: {e}")
    
    def cleanup_all(self):
        """Limpa todos os recursos alocados."""
        with self._worker_lock:
            worker_ids = list(self._active_workers.keys())
            for worker_id in worker_ids:
                self.release_resources(worker_id)
        
        self.logger.info("Todos os recursos Docker limpos")
