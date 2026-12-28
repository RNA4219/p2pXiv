'use strict';

(() => {
  // API が返す原文をキーにする。各配列の順序は languages と共通。
  const languages = ['en', 'zh', 'ko', 'es', 'fr'];
  const messages = new Map([
    ["保存したZIPが見つかりません。", [
      "The saved ZIP is missing.",
      "找不到已保存的 ZIP。",
      "저장된 ZIP 파일을 찾을 수 없습니다.",
      "No se encuentra el ZIP guardado.",
      "Le ZIP enregistré est introuvable.",
    ]],
    ["ZIPのSHA-256が一致しません。配布を停止しました。", [
      "The ZIP’s SHA-256 does not match. Sharing has stopped.",
      "ZIP 的 SHA-256 不一致，已停止共享。",
      "ZIP의 SHA-256이 일치하지 않아 공유를 중지했습니다.",
      "El SHA-256 del ZIP no coincide. Se ha detenido la distribución.",
      "Le SHA-256 du ZIP ne correspond pas. Le partage a été arrêté.",
    ]],
    ["ZIPを読み取れません。保存先を確認してください。", [
      "Cannot read the ZIP. Check the save location.",
      "无法读取 ZIP。请检查保存位置。",
      "ZIP을 읽을 수 없습니다. 저장 위치를 확인하세요.",
      "No se puede leer el ZIP. Comprueba la carpeta de destino.",
      "Impossible de lire le ZIP. Vérifiez le dossier de destination.",
    ]],
    ["保存先の空き容量が不足しています。他の受信を一時停止するか、空き容量を増やしてください。", [
      "Not enough disk space. Pause other downloads or free up space.",
      "保存位置的可用空间不足。请暂停其他下载或释放空间。",
      "저장 공간이 부족합니다. 다른 다운로드를 일시 정지하거나 여유 공간을 확보하세요.",
      "No hay suficiente espacio en disco. Pausa otras descargas o libera espacio.",
      "Espace disque insuffisant. Mettez d’autres téléchargements en pause ou libérez de l’espace.",
    ]],
    ["保存先の空き容量を確認できません。", [
      "Unable to check free space at the save location.",
      "无法检查保存位置的可用空间。",
      "저장 위치의 여유 공간을 확인할 수 없습니다.",
      "No se puede comprobar el espacio libre en la carpeta de destino.",
      "Impossible de vérifier l’espace libre dans le dossier de destination.",
    ]],
    ["転送状態が変わりました。一覧を更新してください。", [
      "Transfer status changed. Refresh the list.",
      "传输状态已更改。请刷新列表。",
      "전송 상태가 변경되었습니다. 목록을 새로 고치세요.",
      "El estado de la transferencia ha cambiado. Actualiza la lista.",
      "L’état du transfert a changé. Actualisez la liste.",
    ]],
    ["配布範囲が変わりました。一覧を更新してください。", [
      "Sharing scope changed. Refresh the list.",
      "分享范围已更改。请刷新列表。",
      "배포 범위가 변경되었습니다. 목록을 새로 고치세요.",
      "El alcance del intercambio ha cambiado. Actualiza la lista.",
      "La portée du partage a changé. Actualisez la liste.",
    ]],
    ["論文 ID を確認してください。", [
      "Check the paper ID.",
      "请检查论文 ID。",
      "논문 ID를 확인하세요.",
      "Comprueba el ID del artículo.",
      "Vérifiez l’identifiant de l’article.",
    ]],
    ["入出力フォルダーにリンクは使えません。", [
      "The input and output folders cannot be links.",
      "输入和输出文件夹不能是链接。",
      "입력 및 출력 폴더에는 링크를 사용할 수 없습니다.",
      "Las carpetas de entrada y salida no pueden ser enlaces.",
      "Les dossiers d’entrée et de sortie ne peuvent pas être des liens.",
    ]],
    ["inbox 直下の通常ファイルを指定してください。", [
      "Choose a regular file directly inside the inbox folder.",
      "请选择直接存放在 inbox 文件夹中的普通文件。",
      "inbox 폴더 바로 아래에 있는 일반 파일을 선택하세요.",
      "Elige un archivo normal ubicado directamente en la carpeta inbox.",
      "Choisissez un fichier ordinaire situé directement dans le dossier inbox.",
    ]],
    ["ファイルが変更されました。再度指定してください。", [
      "The file has changed. Select it again.",
      "文件已更改，请重新选择。",
      "파일이 변경되었습니다. 다시 선택하세요.",
      "El archivo ha cambiado. Vuelve a seleccionarlo.",
      "Le fichier a été modifié. Sélectionnez-le de nouveau.",
    ]],
    ["論文が見つかりません。", [
      "Paper not found.",
      "找不到论文。",
      "논문을 찾을 수 없습니다.",
      "No se ha encontrado el artículo.",
      "Article introuvable.",
    ]],
    ["ファイルが見つからないか、操作できません。", [
      "The file is missing or inaccessible.",
      "找不到文件或无法操作该文件。",
      "파일을 찾을 수 없거나 파일을 처리할 수 없습니다.",
      "No se encuentra el archivo o no se puede acceder a él.",
      "Le fichier est introuvable ou inaccessible.",
    ]],
    ["検索語は500文字以内で入力してください。", [
      "Limit your search to 500 characters.",
      "搜索内容不能超过 500 个字符。",
      "검색어는 500자 이내로 입력하세요.",
      "La búsqueda no puede tener más de 500 caracteres.",
      "Limitez votre recherche à 500 caractères.",
    ]],
    ["PDF の上限は100 MiBです。", [
      "PDF files cannot exceed 100 MiB.",
      "PDF 文件不能超过 100 MiB。",
      "PDF 파일은 최대 100 MiB까지 허용됩니다.",
      "Los archivos PDF no pueden superar los 100 MiB.",
      "La taille des fichiers PDF est limitée à 100 Mio.",
    ]],
    [".torrent の上限は4 MiBです。", [
      ".torrent files cannot exceed 4 MiB.",
      ".torrent 文件不能超过 4 MiB。",
      ".torrent 파일은 최대 4 MiB까지 허용됩니다.",
      "Los archivos .torrent no pueden superar los 4 MiB.",
      "La taille des fichiers .torrent est limitée à 4 Mio.",
    ]],
    ["マグネットリンクを確認してください。", [
      "Check the magnet link.",
      "请检查磁力链接。",
      "마그넷 링크를 확인하세요.",
      "Comprueba el enlace magnet.",
      "Vérifiez le lien magnet.",
    ]],
    ["outbox に同名のファイルがあります。", [
      "A file with this name already exists in outbox.",
      "outbox 文件夹中已有同名文件。",
      "outbox 폴더에 같은 이름의 파일이 있습니다.",
      "Ya hay un archivo con ese nombre en outbox.",
      "Un fichier du même nom existe déjà dans le dossier outbox.",
    ]],
    ["ローカルからのみ利用できます。", [
      "Access is limited to this device.",
      "仅限本机访问。",
      "이 기기에서만 사용할 수 있습니다.",
      "Solo se puede acceder desde este dispositivo.",
      "L’accès est limité à cet appareil.",
    ]],
    ["MCP 認証が必要です。", [
      "MCP authentication is required.",
      "需要进行 MCP 身份验证。",
      "MCP 인증이 필요합니다.",
      "Se requiere autenticación para MCP.",
      "Une authentification MCP est nécessaire.",
    ]],
    ["操作を確認できません。", [
      "The action could not be verified.",
      "无法验证此操作。",
      "요청한 작업을 확인할 수 없습니다.",
      "No se ha podido verificar la acción.",
      "Impossible de vérifier cette action.",
    ]],
    ["multipart/form-data で送信してください。", [
      "Submit the data as multipart/form-data.",
      "请使用 multipart/form-data 格式提交。",
      "multipart/form-data 형식으로 전송하세요.",
      "Envía los datos en formato multipart/form-data.",
      "Envoyez les données au format multipart/form-data.",
    ]],
    ["ファイルサイズが上限を超えています。", [
      "The file exceeds the size limit.",
      "文件大小超出限制。",
      "파일 크기가 제한을 초과했습니다.",
      "El archivo supera el límite de tamaño.",
      "Le fichier dépasse la taille maximale autorisée.",
    ]],
    ["送信形式を確認してください。", [
      "Check the request format.",
      "请检查提交格式。",
      "전송 형식을 확인하세요.",
      "Comprueba el formato de la solicitud.",
      "Vérifiez le format de la requête.",
    ]],
    ["送信項目を確認してください。", [
      "Check the submitted fields.",
      "请检查提交的字段。",
      "제출한 항목을 확인하세요.",
      "Comprueba los campos enviados.",
      "Vérifiez les champs envoyés.",
    ]],
    ["ファイルの指定を確認してください。", [
      "Check the file selection.",
      "请检查所选文件。",
      "선택한 파일을 확인하세요.",
      "Comprueba el archivo seleccionado.",
      "Vérifiez le fichier sélectionné.",
    ]],
    ["転送開始の指定を確認してください。", [
      "Check whether the transfer should start immediately.",
      "请检查是否立即开始传输的设置。",
      "전송을 바로 시작할지 확인하세요.",
      "Comprueba si la transferencia debe iniciarse de inmediato.",
      "Vérifiez si le transfert doit démarrer immédiatement.",
    ]],
    ["MCP トークンを確認してください。", [
      "Check the MCP token.",
      "请检查 MCP 令牌。",
      "MCP 토큰을 확인하세요.",
      "Comprueba el token de MCP.",
      "Vérifiez le jeton MCP.",
    ]],
    ["PDF を選択してください。", [
      "Choose a PDF file.",
      "请选择 PDF 文件。",
      "PDF 파일을 선택하세요.",
      "Selecciona un archivo PDF.",
      "Sélectionnez un fichier PDF.",
    ]],
    [".torrent またはマグネットリンクのいずれかを指定してください。", [
      "Provide either a .torrent file or a magnet link, but not both.",
      "请提供 .torrent 文件或磁力链接，二选一。",
      ".torrent 파일과 마그넷 링크 중 하나만 지정하세요.",
      "Indica un archivo .torrent o un enlace magnet, pero no ambos.",
      "Indiquez soit un fichier .torrent, soit un lien magnet, mais pas les deux.",
    ]],
    ["ローカルモードでは同じ端末のピアを指定してください。", [
      "In local mode, choose a peer on this device.",
      "在本地模式下，请指定本机上的节点。",
      "로컬 모드에서는 같은 기기의 피어를 지정하세요.",
      "En modo local, selecciona un par en este dispositivo.",
      "En mode local, choisissez un pair sur cet appareil.",
    ]],
    ["保存先を確認できません。", [
      "The save location could not be verified.",
      "无法确认保存位置。",
      "저장 위치를 확인할 수 없습니다.",
      "No se ha podido verificar la ubicación de destino.",
      "Impossible de vérifier l’emplacement de sauvegarde.",
    ]],
    ["ファイルが保存領域の外にあります。", [
      "The file is outside the storage directory.",
      "文件位于存储目录之外。",
      "파일이 저장 폴더 밖에 있습니다.",
      "El archivo está fuera de la carpeta de almacenamiento.",
      "Le fichier se trouve en dehors du dossier de stockage.",
    ]],
    ["Torrentの識別子が一致しません。", [
      "The torrent ID does not match.",
      "种子标识符不匹配。",
      "토렌트 식별자가 일치하지 않습니다.",
      "El identificador del torrent no coincide.",
      "L’identifiant du torrent ne correspond pas.",
    ]],
    ["Torrentを読み込めません。登録済みか確認してください。", [
      "Could not load the torrent. Check whether it has already been added.",
      "无法加载种子。请检查是否已添加过该种子。",
      "토렌트를 불러올 수 없습니다. 이미 추가한 토렌트인지 확인하세요.",
      "No se ha podido cargar el torrent. Comprueba si ya lo has añadido.",
      "Impossible de charger le torrent. Vérifiez si vous l’avez déjà ajouté.",
    ]],
    ["同じTorrentがすでに登録されています。", [
      "This torrent has already been added.",
      "该种子已添加。",
      "이미 추가한 토렌트입니다.",
      "Este torrent ya se ha añadido.",
      "Ce torrent a déjà été ajouté.",
    ]],
    ["保存済みのデータと一致しません。", [
      "The data does not match the saved copy.",
      "数据与已保存的副本不一致。",
      "저장된 데이터와 일치하지 않습니다.",
      "Los datos no coinciden con la copia guardada.",
      "Les données ne correspondent pas à la copie enregistrée.",
    ]],
    ["読み込み中にPDFが変更されました。", [
      "The PDF changed while it was being read.",
      "读取过程中 PDF 文件已被修改。",
      "PDF를 읽는 도중 파일이 변경되었습니다.",
      "El PDF se ha modificado durante la lectura.",
      "Le PDF a été modifié pendant la lecture.",
    ]],
    ["受信したメタデータの識別子が一致しません。", [
      "The ID in the downloaded metadata does not match.",
      "下载的元数据中的标识符不匹配。",
      "받은 메타데이터의 식별자가 일치하지 않습니다.",
      "El identificador de los metadatos recibidos no coincide.",
      "L’identifiant des métadonnées reçues ne correspond pas.",
    ]],
    ["転送に失敗しました。保存先と空き容量を確認してください。", [
      "Transfer failed. Check the save location and available disk space.",
      "传输失败。请检查保存位置和可用磁盘空间。",
      "전송하지 못했습니다. 저장 위치와 남은 디스크 공간을 확인하세요.",
      "La transferencia ha fallado. Comprueba la carpeta de destino y el espacio libre en disco.",
      "Le transfert a échoué. Vérifiez le dossier de destination et l’espace disque disponible.",
    ]],
    ["転送処理に失敗しました。", [
      "Transfer failed.",
      "传输失败。",
      "전송하지 못했습니다.",
      "La transferencia ha fallado.",
      "Le transfert a échoué.",
    ]],
    ["開始または一時停止を選択してください。", [
      "Choose Start or Pause.",
      "请选择开始或暂停。",
      "시작 또는 일시 정지를 선택하세요.",
      "Selecciona Iniciar o Pausar.",
      "Choisissez Démarrer ou Mettre en pause.",
    ]],
    ["確認済みのPDFがありません。", [
      "No verified PDF is available.",
      "没有已通过校验的 PDF。",
      "검증이 완료된 PDF가 없습니다.",
      "No hay ningún PDF verificado disponible.",
      "Aucun PDF vérifié n’est disponible.",
    ]],
    ["ファイルの内容がPDFではありません。", [
      "The file content is not in PDF format.",
      "文件内容不是 PDF 格式。",
      "파일 내용이 PDF 형식이 아닙니다.",
      "El contenido del archivo no está en formato PDF.",
      "Le contenu du fichier n’est pas au format PDF.",
    ]],
    ["PDFが変更されています。再確認してください。", [
      "The PDF has changed. Verify it again.",
      "PDF 文件已更改，请重新校验。",
      "PDF가 변경되었습니다. 다시 검증하세요.",
      "El PDF ha cambiado. Vuelve a verificarlo.",
      "Le PDF a été modifié. Vérifiez-le à nouveau.",
    ]],
    ["保存済みのPDFと一致しません。", [
      "The PDF does not match the saved copy.",
      "PDF 与已保存的副本不一致。",
      "저장된 PDF와 일치하지 않습니다.",
      "El PDF no coincide con la copia guardada.",
      "Le PDF ne correspond pas à la copie enregistrée.",
    ]],
    ["Torrentの情報を取得してから保存してください。", [
      "Wait for the torrent metadata to download before saving.",
      "请等待种子元数据下载完成后再保存。",
      "토렌트 메타데이터를 받은 후 저장하세요.",
      "Espera a que se descarguen los metadatos del torrent antes de guardarlo.",
      "Attendez le téléchargement des métadonnées du torrent avant de l’enregistrer.",
    ]],
    ["使用できないファイル名が含まれます。", [
      "One or more file names are invalid.",
      "包含无效的文件名。",
      "사용할 수 없는 파일 이름이 있습니다.",
      "Hay nombres de archivo no válidos.",
      "Un ou plusieurs noms de fichiers ne sont pas valides.",
    ]],
    ["1件の上限は2 GiB、2,048ファイルです。", [
      "Each torrent is limited to 2 GiB and 2,048 files.",
      "每个种子最多可包含 2,048 个文件，总大小不得超过 2 GiB。",
      "토렌트 하나당 최대 2 GiB, 파일 2,048개까지 허용됩니다.",
      "Cada torrent admite un máximo de 2 GiB y 2048 archivos.",
      "Chaque torrent est limité à 2 Gio et à 2 048 fichiers.",
    ]],
    ["シンボリックリンクを含むTorrentは扱えません。", [
      "Torrents containing symbolic links are not supported.",
      "不支持包含符号链接的种子。",
      "심볼릭 링크가 포함된 토렌트는 지원하지 않습니다.",
      "No se admiten torrents que contengan enlaces simbólicos.",
      "Les torrents contenant des liens symboliques ne sont pas pris en charge.",
    ]],
    ["ファイル名の重複または深すぎる階層があります。", [
      "Some file names are duplicated or folders are nested too deeply.",
      "文件名重复或目录层级过深。",
      "파일 이름이 중복되거나 폴더 계층이 너무 깊습니다.",
      "Hay nombres de archivo duplicados o demasiados niveles de carpetas.",
      "Des noms de fichiers sont en double ou les dossiers sont trop imbriqués.",
    ]],
    ["Torrentにファイルがありません。", [
      "The torrent contains no files.",
      "种子中没有文件。",
      "토렌트에 파일이 없습니다.",
      "El torrent no contiene archivos.",
      "Le torrent ne contient aucun fichier.",
    ]],
    ["Torrentの識別子がありません。", [
      "The torrent ID is missing.",
      "种子缺少标识符。",
      "토렌트 식별자가 없습니다.",
      "Falta el identificador del torrent.",
      "L’identifiant du torrent est manquant.",
    ]],
    ["正しい .torrent ファイルを選択してください。", [
      "Choose a valid .torrent file.",
      "请选择有效的 .torrent 文件。",
      "올바른 .torrent 파일을 선택하세요.",
      "Selecciona un archivo .torrent válido.",
      "Sélectionnez un fichier .torrent valide.",
    ]],
    ["magnet:? から始まるリンクを指定してください。", [
      "Enter a link starting with magnet:?",
      "请输入以 magnet:? 开头的链接。",
      "magnet:?로 시작하는 링크를 입력하세요.",
      "Introduce un enlace que empiece por magnet:?",
      "Saisissez un lien commençant par magnet:?",
    ]],
    ["マグネットリンクの識別子を確認してください。", [
      "Check the identifier in the magnet link.",
      "请检查磁力链接中的标识符。",
      "마그넷 링크의 식별자를 확인하세요.",
      "Comprueba el identificador del enlace magnet.",
      "Vérifiez l’identifiant du lien magnet.",
    ]],
    ["100 MiB以下のPDFを選択してください。", [
      "Choose a PDF file of 100 MiB or less.",
      "请选择不超过 100 MiB 的 PDF 文件。",
      "100 MiB 이하의 PDF 파일을 선택하세요.",
      "Selecciona un PDF de 100 MiB o menos.",
      "Sélectionnez un PDF de 100 Mio maximum.",
    ]],
    ["PDFの先頭を確認できません。", [
      "The PDF header could not be verified.",
      "无法验证 PDF 文件头。",
      "PDF 파일의 헤더를 확인할 수 없습니다.",
      "No se ha podido verificar la cabecera del PDF.",
      "Impossible de vérifier l’en-tête du PDF.",
    ]],
  ]);
  messages.set('PDFは100 MiBまでです。', messages.get('PDF の上限は100 MiBです。'));
  messages.set('.torrent は4 MiB以内で指定してください。', messages.get('.torrent の上限は4 MiBです。'));

  for (const suffix of ['.pdf', '.torrent']) {
    messages.set('フォルダーを含まない ' + suffix + ' ファイル名を指定してください。', [
      'Enter a ' + suffix + ' file name without a folder path.',
      '请输入不含文件夹路径的 ' + suffix + ' 文件名。',
      '폴더 경로를 제외하고 ' + suffix + ' 파일 이름만 입력하세요.',
      'Indica el nombre del archivo ' + suffix + ' sin la ruta de la carpeta.',
      'Indiquez le nom du fichier ' + suffix + ' sans le chemin du dossier.',
    ]);
  }

  const fields = new Map([
    ['title', ['Title', '标题', '제목', 'Título', 'Titre']],
    ['authors', ['Authors', '作者', '저자', 'Autores', 'Auteurs']],
    ['abstract', ['Abstract', '摘要', '초록', 'Resumen', 'Résumé']],
    ['category', ['Subject', '学科', '분야', 'Disciplina', 'Discipline']],
    ['license', ['License', '许可证', '라이선스', 'Licencia', 'Licence']],
    ['doi', ['DOI', 'DOI', 'DOI', 'DOI', 'DOI']],
  ]);

  window.translateP2pError = (message, lang) => {
    const index = languages.indexOf(lang);
    if (index < 0 || typeof message !== 'string') return message;
    const translated = messages.get(message);
    if (translated) return translated[index];

    // サーバーの上限値をそのまま使う。未知の項目・文言は変更しない。
    const limit = /^([a-z]+) を ([1-9][0-9]*) 文字以内で入力してください。$/.exec(message);
    if (!limit || !fields.has(limit[1])) return message;
    const field = fields.get(limit[1])[index], count = limit[2];
    return [
      'Limit “' + field + '” to ' + count + ' characters.',
      '“' + field + '”不能超过 ' + count + ' 个字符。',
      '‘' + field + '’ 항목은 ' + count + '자 이내로 입력하세요.',
      'El campo «' + field + '» admite un máximo de ' + count + ' caracteres.',
      'Le champ « ' + field + ' » est limité à ' + count + ' caractères.',
    ][index];
  };
})();
