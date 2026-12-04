# Arquivo Web

Interface em português para gerar cópias offline de sites públicos. O GitHub Pages serve a interface, e o GitHub Actions baixa os arquivos, executa o Chromium quando solicitado e gera o ZIP. O computador usado para acessar a interface só envia o pedido, acompanha o andamento e baixa o resultado.

## Publicação

1. Crie um repositório no GitHub e envie o conteúdo da pasta deste projeto, incluindo `.github/workflows/`, para a branch padrão. Por exemplo, em uma pasta nova e com um repositório vazio já criado:

   ```sh
   git init -b main
   git add .
   git commit -m "Publicar Arquivo Web"
   git remote add origin https://github.com/USUARIO/REPOSITORIO.git
   git push -u origin main
   ```
2. No repositório, abra **Settings → Pages** e escolha **Deploy from a branch → main → / (root)** ou **GitHub Actions** em **Source**. No modo GitHub Actions, se o primeiro push ocorreu antes dessa configuração, execute **Actions → Publicar interface no GitHub Pages → Run workflow**. O endereço publicado aparece em **Settings → Pages**.
3. Na página publicada, informe o endereço do site e clique em **Continuar pelo GitHub**. Copie a configuração e abra o link **Capturar site**. Com uma conta com acesso de escrita ao repositório, clique em **Run workflow**, cole a configuração em **Opções avançadas em JSON** e confirme. O endereço e as opções já estão incluídos.

Para iniciar e acompanhar a captura diretamente no painel, use a conexão opcional em **Conectar GitHub**. Ela usa um token fine-grained limitado ao repositório com **Actions: Read and write**, **Checks: Read-only** e **Contents: Read-only**. O token fica em memória na aba e é enviado apenas à API do GitHub.

[Configurar o GitHub Pages](https://docs.github.com/pt/pages/getting-started-with-github-pages/configuring-a-publishing-source-for-your-github-pages-site) · [Criar um token fine-grained](https://github.com/settings/personal-access-tokens/new)

## Capturar e baixar

- **Automática** usa a versão online e tenta recuperar uma cópia arquivada quando o site estiver fora do ar. **Site online** usa a versão atual. **Wayback** começa pelo Internet Archive e aceita uma data aproximada.
- A descoberta ampliada usa sitemaps, feeds, a API pública do WordPress, referências explícitas a arquivos e source maps publicados. O Chromium vem selecionado nas novas capturas online e roda no GitHub. A cópia inclui módulos JavaScript, modelos 3D referenciados e respostas públicas observadas durante a abertura da página. A captura trabalha com páginas e recursos públicos que você tem autorização para copiar.
- **Capturar arquivos carregados sob demanda** vem ativado. O motor procura arquivos e módulos indicados pelo aplicativo, inclusive nos mapas de chunks do bundler, para alcançar recursos que não carregam na primeira tela. Essa descoberta amplia a cobertura do front-end; URLs calculadas a partir de dados indisponíveis ainda podem ficar de fora.
- Em **Outros endereços do aplicativo**, informe até 10 URLs públicas, uma por linha. Use o campo para incluir um editor ou painel que abre em outro domínio ou subdomínio. Todos os endereços compartilham os limites de páginas, profundidade, tempo e tamanho da captura.
- Rotas com fragmento, como `https://app.exemplo.com/#/editor`, são preservadas nos endereços de entrada informados explicitamente; isso não ativa a descoberta automática de todas as rotas com `#` do aplicativo.
- **Espera após abrir cada página** controla o tempo adicional de observação do Chromium: entre 1.000 e 15.000 milissegundos, com 2.500 como padrão. Aumente quando a interface demora a carregar. Uma espera maior deixa menos tempo para percorrer outras páginas; o campo não se aplica quando a renderização está desligada ou no modo Wayback.
- O painel **Atividade** consulta o progresso, o log e o resultado no GitHub. **Parar captura** inicia um segundo workflow curto para solicitar uma parada que preserve a cópia parcial. A solicitação pode aguardar um runner livre.
- Em **Histórico**, abra uma execução e clique em **Retomar** para reaproveitar o pacote anterior. O pacote precisa estar disponível e pertencer ao mesmo domínio. A retomada preserva os arquivos, mas reinicia a descoberta a partir dos endereços configurados; ela não continua automaticamente da última página visitada. Com Chromium ativo, as páginas são renderizadas novamente.
- O botão **Baixar ZIP** aponta para o artefato do GitHub. O GitHub pode pedir login para baixá-lo. Os artefatos são guardados por até 14 dias, conforme a política do repositório.

Os logs e os artefatos acompanham as permissões do repositório. Em um repositório público, outras pessoas podem ter acesso aos logs e aos resultados disponíveis. As execuções e o armazenamento seguem as cotas do GitHub. Cada captura tem até 38 minutos de trabalho no motor, mais a preparação e o upload. O pacote tem limite de 2 GiB de conteúdo e cada resposta HTTP tem limite de 128 MiB.

### Executar pela aba Actions

Em **Actions → Capturar site → Run workflow**, cole a URL em **Endereço do site** e confirme com sua conta do GitHub. O campo JSON é opcional e também aceita a configuração completa da interface. Exemplo:

```json
{"url":"https://example.org","pages":30,"depth":4,"mode":"live"}
```

As chaves adicionais são `wide`, `deep`, `bundles`, `render`, `fallback`, `unlimited`, `demo` (booleanos), `snapshot` (data AAAAMMDD) e `resume` (ID da execução anterior, como texto). `bundles` é `true` por padrão. `extra_urls` aceita uma lista de até 10 endereços HTTP/HTTPS públicos, com no máximo 1.500 caracteres cada; `settle_ms` aceita um inteiro entre 1000 e 15000, com padrão 2500. A retomada preserva essas opções quando elas estão no histórico; capturas antigas usam os novos valores padrão.

O workflow publica o artefato **site.zip**. O pedido de parada também pode ser enviado manualmente com `{"operation":"stop","target":"ID_DA_EXECUÇÃO"}`.

### Quando o editor abre em outro endereço

O endereço de apresentação de um produto nem sempre contém o aplicativo. Por exemplo, a página `https://creativestar.store/en` referencia um aplicativo em `https://app.creativestar.store/` e o editor PhotoStar em `https://editor.creativestar.store/en/tools/thumbnail-editor`. Capturar apenas a página de apresentação pode guardar textos e prévias sem guardar os arquivos do editor.

Para incluir esses endereços na fila de descoberta, use a URL principal no formulário e as outras duas URLs em **Outros endereços do aplicativo**, ou envie esta configuração pela aba Actions:

```json
{
  "url": "https://creativestar.store/en",
  "mode": "live",
  "bundles": true,
  "render": true,
  "extra_urls": [
    "https://app.creativestar.store/",
    "https://editor.creativestar.store/en/tools/thumbnail-editor"
  ],
  "settle_ms": 5000,
  "pages": 200,
  "depth": 12
}
```

Esse exemplo amplia os endereços visitados e os arquivos públicos procurados. Se uma tela exigir autenticação, somente o conteúdo público acessível antes do login poderá ser capturado. A captura dos sites de origem usa GET/HEAD, não entra em contas, não efetua pagamentos e não contorna controles de acesso. O envio do pedido e o acompanhamento no GitHub usam a API própria do GitHub.

### O que a captura consegue preservar

O pacote reúne o front-end que o servidor entrega publicamente: HTML, CSS, JavaScript, imagens, fontes, modelos e respostas públicas de leitura que forem encontrados. Arquivos de um recurso opcional podem ser descobertos mesmo sem acionar seu botão, quando o código publica os respectivos endereços.

O código do backend, o banco de dados, segredos do servidor e conteúdo protegido por autenticação não são entregues ao navegador e não podem ser recuperados por este processo. Renderização remota, busca ao vivo, salvamento em nuvem e outras funções dependentes de serviços podem continuar indisponíveis offline. Mais tempo de espera, mais páginas ou a descoberta de chunks não substituem esses componentes.

Ao terminar, leia `_relatorio.txt`: uma captura pode ser parcial por recursos ausentes, erros, URLs dinâmicas ou limites atingidos. O diagnóstico `_arquivo_web/cobertura.json` lista dependências declaradas, arquivos ausentes, páginas externas não seguidas e erros observados. Para um aplicativo próprio funcionar integralmente sem o servidor original, obtenha também seu código-fonte, os arquivos de dados necessários e uma implementação local das funções do backend.

Módulos JavaScript declarados têm prioridade entre as páginas, para que uma varredura longa não deixe todos os imports sob demanda esperando até o fim. Se uma captura parcial já trouxe muitas páginas e faltam principalmente arquivos de um editor, retome o pacote com os endereços desse editor em `extra_urls`, desative a descoberta ampliada (`deep: false`), mantenha `bundles: true` e limite páginas e profundidade. Isso concentra a nova execução nos endereços informados e nas dependências declaradas, preservando o conteúdo anterior.

## Abrir a cópia offline

Extraia o arquivo `site.zip` baixado. A pasta inclui o relatório `_relatorio.txt`, os arquivos do site e um servidor local simples para servir os links e recursos da cópia. Com Python 3.9 ou mais novo instalado, abra `INICIAR_SITE.bat` no Windows ou rode `sh INICIAR_SITE.sh` no macOS e Linux.

O servidor local abre a página solicitada. O relatório identifica recursos que falharam, limites atingidos e dependências dinâmicas. Requisições GET capturadas (como uma textura já gerada) podem ser reproduzidas offline. No Skin Creator do Starlight, a página e os modelos abrem localmente. Ao escolher uma cor ou um acessório que gere uma textura nova, o navegador consulta a API pública do Starlight pela internet. As respostas já incluídas no ZIP continuam disponíveis offline.

O pacote contém os arquivos públicos entregues ao navegador. Recursos externos indisponíveis, serviços de autenticação e funções que dependem do backend original podem ficar incompletos. A opção de sessão offline inclui uma página independente, `DEMONSTRACAO_LOCAL.html`, com perfis fictícios. Para adicioná-la a uma cópia existente, copie `web/demo.html` para a raiz da cópia com esse nome.

## Testar alterações no programa

Os testes usam respostas HTTP controladas e servidores locais; não capturam sites de terceiros nem enviam pedidos ao GitHub. Com Python e Node instalados:

```sh
python -m pip install -r requirements.txt -r requirements-render.txt
python -m playwright install chromium
python -m unittest discover -s tests -v
```

A suíte verifica descoberta de dependências, retomada, relatórios, limites de escopo, reprodução offline e o formulário. Os testes locais de navegador são sinalizados como não executados quando falta Chromium. No workflow **Testar captura e reprodução offline**, executado em pull requests e na branch principal, Chromium é obrigatório: a falta do navegador faz a verificação falhar.
